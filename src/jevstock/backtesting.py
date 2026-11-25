"""Daily experiments sharing the same decision function and transactional ledger."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from datetime import date
from pathlib import Path

from .data import Snapshot
from .decisions import STRATEGY_VERSION, StrategyParams, decide
from .events import EventFact
from .trading import Ledger, TradingError, fen, rules_for_day


def run_backtest(
    snapshot: Snapshot,
    folder: Path,
    symbols: list[str],
    start: date,
    end: date,
    cash: str,
    params: StrategyParams,
    events_at: Callable[[date], list[EventFact]] | None,
    progress: Callable[[str, int, int], None] = lambda *_: None,
    entry_review: Callable | None = None,
) -> dict:
    if start not in snapshot.calendar or end not in snapshot.calendar or start >= end:
        raise ValueError("回测区间需要至少两个资料内交易日")
    if not symbols or not set(symbols) <= {c.symbol for c in snapshot.companies}:
        raise ValueError("回测证券池无效")
    days = [d for d in snapshot.calendar if start <= d <= end]
    expected_rules = rules_for_day(start)
    by_key = {(b.symbol, b.date): b for b in snapshot.bars}
    for day in days:
        if rules_for_day(day) != expected_rules:
            raise ValueError("回测跨越市场规则版本，请分段运行")
        for symbol in symbols:
            bar = by_key.get((symbol, day))
            if (
                bar is None
                or bar.special_treatment is not False
                or bar.price_limit_exception is not False
                or bar.corporate_action is not False
                or bar.suspended is None
            ):
                raise ValueError(f"{symbol} {day} 的行情或历史规则标记缺失／待核验，不能回测")
    groups = ["price", "buy_hold", "cash"]
    if events_at is not None:
        groups.insert(0, "events")
    if entry_review is not None:
        if events_at is None:
            raise ValueError("AI 入场对照需要公告事件")
        groups.insert(0, "ai_events")
    ledgers, accounts, traces = {}, {}, {}
    folder.mkdir(parents=True, exist_ok=True)
    for group in groups:
        ledger = Ledger(folder / f"{group}.sqlite", snapshot)
        ledgers[group] = ledger
        accounts[group] = ledger.create_account(group, start, cash)
        traces[group] = []
    for index, day in enumerate(days):
        progress("historical_decisions", index, len(days))
        facts = events_at(day) if events_at else []
        for group in groups:
            ledger, account = ledgers[group], accounts[group]
            state = ledger.state(account)
            if group == "cash":
                rows = []
            else:
                rows = decide(
                    snapshot,
                    day,
                    symbols,
                    facts if group in {"events", "ai_events"} else [],
                    state,
                    params,
                    use_events=group in {"events", "ai_events"},
                    buy_hold=group == "buy_hold",
                )
                if group == "ai_events" and day != end:
                    rows = entry_review(rows)
            for row in rows:
                if row["action"] in {"buy", "sell"} and day != end:
                    event = row["event"]
                    provenance = None
                    if event:
                        provenance = {
                            "run_id": event["research_id"],
                            "as_of": event["research_as_of"],
                            "snapshot_sha256": snapshot.digest,
                            "plan_id": event["plan_id"],
                            "update_id": event["update_id"],
                        }
                    try:
                        order = ledger.submit(
                            account,
                            row["symbol"],
                            row["action"],
                            row["quantity"],
                            row["limit"],
                            f"{group}:{day}:{row['symbol']}:{row['action']}",
                            research=provenance,
                        )
                        row["order_id"] = order["id"]
                    except TradingError as exc:
                        row["execution_error"] = str(exc)
                elif row["action"] in {"buy", "sell"}:
                    row["execution_error"] = "回测末日没有区间内的下一开盘，不提交新订单"
                traces[group].append(row)
            if day != end:
                ledger.advance(account, f"advance:{day}")
    outcomes = []
    for group in groups:
        state = ledgers[group].state(accounts[group])
        filled = [o for o in state["orders"] if o["state"] == "filled"]
        outcomes.append(
            {
                "group": group,
                "account_id": accounts[group],
                "initial_cash_fen": fen(cash),
                "equity_fen": state["equity"],
                "pnl_fen": state["equity"] - fen(cash),
                "return": state["equity"] / fen(cash) - 1,
                "max_drawdown": state["max_drawdown"],
                "fees_fen": sum(sum(json.loads(o["fee_json"]).values()) for o in filled),
                "filled_orders": len(filled),
                "open_positions": state["positions"],
                "equity_history": state["equity_history"],
                "orders": state["orders"],
                "decisions": traces[group],
            }
        )
    by_action = {group: {(r["as_of"], r["symbol"]): r for r in traces[group]} for group in groups}
    differences = []
    ai_differences = []
    if "events" in groups:
        for key, event in by_action["events"].items():
            price = by_action["price"][key]
            if (event["action"], event["quantity"]) != (price["action"], price["quantity"]):
                differences.append(
                    {
                        "day": key[0],
                        "symbol": key[1],
                        "event_action": event["action"],
                        "event_quantity": event["quantity"],
                        "price_action": price["action"],
                        "price_quantity": price["quantity"],
                        "reasons": event["reasons"],
                        "event": event["event"],
                    }
                )
    if "ai_events" in groups:
        for key, row in by_action["ai_events"].items():
            rule = by_action["events"][key]
            if (row["action"], row["quantity"]) != (rule["action"], rule["quantity"]):
                ai_differences.append(
                    {
                        "day": key[0],
                        "symbol": key[1],
                        "ai_action": row["action"],
                        "ai_quantity": row["quantity"],
                        "rule_action": rule["action"],
                        "rule_quantity": rule["quantity"],
                        "review": row.get("ai_review"),
                        "reasons": row["reasons"],
                    }
                )
    progress("completed", len(days), len(days))
    return {
        "id": folder.name if len(folder.name) == 32 else uuid.uuid4().hex,
        "dataset_key": snapshot.digest,
        "snapshot_id": snapshot.id,
        "symbols": symbols,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "params": params.model_dump(),
        "rules": expected_rules,
        "groups": outcomes,
        "differences": differences,
        "ai_differences": ai_differences,
        "strategy_version": STRATEGY_VERSION,
        "valuation": "期末按收盘价估值，未平仓与未成交逐项保留，没有强制平仓或年化推断",
        "event_research": "historical_experiment" if events_at else "not_requested",
    }
