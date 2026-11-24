"""Small event-strategy experiment over the same transactional paper ledger."""

from __future__ import annotations

import json
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from .data import Snapshot
from .trading import Ledger


def completion_signal(snapshot: Snapshot, report: dict) -> dict:
    if (
        report.get("profile") != "live"
        or report.get("status") != "completed"
        or report.get("snapshot", {}).get("sha256") != snapshot.digest
        or not report.get("model_audit_available")
        or not report.get("queries")
        or not any(c.get("stage") == "slow" and c.get("success") for c in report.get("model_calls", []))
    ):
        raise ValueError("策略信号必须来自同一快照的成功真实 JEVDB/模型研究报告")
    completed = [e for e in report["events"] if e["status"] == "已完成"]
    if not completed:
        raise ValueError("报告没有已核验完成事件，不能生成完成信号")
    event = min(completed, key=lambda e: e["available_at"])
    cutoff = date.fromisoformat(report["task"]["as_of"])
    if cutoff not in snapshot.calendar:
        raise ValueError("研究日期不在回放窗口内")
    document = next((a for a in snapshot.announcements if a.id == event["update_id"]), None)
    if (
        document is None
        or document.role != "update"
        or document.symbol != event["symbol"]
        or document.available_at(snapshot.visibility_calendar).isoformat() != event["available_at"]
    ):
        raise ValueError("信号的公告出处或可见时间与原始快照不符")
    if event["available_at"][:10] > report["task"]["as_of"]:
        raise ValueError("研究报告包含未来事件，拒绝回放")
    return {
        "day": report["task"]["as_of"],
        "symbol": event["symbol"],
        "update_id": event["update_id"],
        "available_at": event["available_at"],
        "research": {
            "run_id": report["id"],
            "as_of": report["task"]["as_of"],
            "snapshot_sha256": snapshot.digest,
        },
    }


def simulate(
    snapshot: Snapshot,
    db: Path,
    name: str,
    quantity: int,
    *,
    signal: dict | None = None,
    holding_sessions: int | None = None,
    baseline: str | None = None,
) -> dict:
    """Run one rule in an independent historical simulation account."""
    if quantity <= 0 or quantity % 100 or baseline not in {None, "buy_hold", "cash"}:
        raise ValueError("策略参数无效")
    if baseline is None and (not signal or holding_sessions is None or holding_sessions < 2):
        raise ValueError("事件策略需要可追溯信号及至少两个持有交易日")
    if baseline is None and date.fromisoformat(signal["day"]) not in snapshot.calendar:
        raise ValueError("信号日期不在回放窗口，不能当作零交易成功回测")
    ledger = Ledger(db, snapshot)
    account = ledger.create_account(name, snapshot.calendar[0])
    symbol = signal["symbol"] if signal else snapshot.companies[0].symbol
    trace = []
    for day in snapshot.calendar:
        state = ledger.state(account)
        assert state["day"] == str(day)
        buy_orders = [o for o in state["orders"] if o["side"] == "buy"]
        sells = [o for o in state["orders"] if o["side"] == "sell"]
        side = None
        if not buy_orders and baseline != "cash":
            if (baseline == "buy_hold" and day == snapshot.calendar[0]) or (
                baseline is None and day.isoformat() == signal["day"]
            ):
                side = "buy"
        elif state["positions"] and not sells:
            buy = next((o for o in buy_orders if o["state"] == "filled"), None)
            held = sum(buy["filled_on"] <= str(d) <= str(day) for d in snapshot.calendar) if buy else 0
            if (baseline == "buy_hold" and day == snapshot.calendar[-2]) or (
                baseline is None and held >= holding_sessions
            ):
                side = "sell"
        if side:
            close = Decimal(snapshot.bar(symbol, day).close)
            limit = (close * (Decimal("1.10") if side == "buy" else Decimal("0.90"))).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            # A marketable limit is still subject to the real ledger's daily
            # band, next-open, cash, T+1 and conservative limit-lock checks.
            order = ledger.submit(
                account,
                symbol,
                side,
                quantity,
                str(limit),
                f"{name}-{side}",
                research=signal["research"] if signal else None,
            )
            trace.append(
                {
                    "decision_day": str(day),
                    "side": side,
                    "close_used": str(close),
                    "limit": str(limit),
                    "order_id": order["id"],
                    "signal_day": signal["day"] if signal else None,
                }
            )
        if day != snapshot.calendar[-1]:
            ledger.advance(account, f"advance-{day}")
    state = ledger.state(account)
    if state["positions"] or any(o["state"] != "filled" for o in state["orders"]):
        raise ValueError("窗口不足以完成策略或委托未成交；不将未完成交易当成功回测")
    buy = next((o for o in state["orders"] if o["side"] == "buy"), None)
    if baseline != "cash" and buy is None:
        raise ValueError("策略未生成买入，不能当作已完成回测")
    capital = buy["fill_price"] * buy["qty"] + sum(json.loads(buy["fee_json"]).values()) if buy else 0
    profit = state["cash"] - state["initial_cash"]
    return {
        "name": name,
        "holding_sessions": holding_sessions,
        "account_id": account,
        "signal": signal,
        "trace": trace,
        "initial_cash_fen": state["initial_cash"],
        "final_cash_fen": state["cash"],
        "pnl_fen": profit,
        "deployed_capital_fen": capital,
        "deployed_return": profit / capital if capital else 0,
        "account_return": profit / state["initial_cash"],
        "max_drawdown": state["max_drawdown"],
        "fees_fen": sum(sum(json.loads(o["fee_json"]).values()) for o in state["orders"]),
        "orders": state["orders"],
        "equity_history": state["equity_history"],
        "state": state,
    }


def compare_rules(
    snapshot: Snapshot,
    db: Path,
    signal: dict,
    quantity: int = 100,
    holding_periods: tuple[int, ...] = (3, 2, 4),
) -> list[dict]:
    # 各组用同一段行情，每次 simulate 独立开户，委托和持仓也各自记录。
    rows = [
        simulate(snapshot, db, f"完成公告-持有{days}日", quantity, signal=signal, holding_sessions=days)
        for days in holding_periods
    ]
    for label, baseline in (("窗口买入持有", "buy_hold"), ("持有现金", "cash")):
        rows.append(simulate(snapshot, db, label, quantity, baseline=baseline))
    return rows
