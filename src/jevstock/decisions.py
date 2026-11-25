"""Explainable close-of-day decisions. No UI, HTTP, PDF parsing or order writes."""

from __future__ import annotations

import json
import math
import statistics
import tomllib
from collections import deque
from datetime import date, datetime, time
from decimal import Decimal
from itertools import pairwise

from pydantic import Field

from .config import ROOT
from .data import SHANGHAI, Snapshot, StrictModel
from .events import EventFact, latest_event_facts
from .trading import fees, fen, price_band, rules_for_day

STRATEGY_VERSION = "event-risk-v2"


class StrategyParams(StrictModel):
    trend_window: int = Field(default=5, ge=2, le=250)
    volatility_window: int = Field(default=5, ge=2, le=250)
    max_event_age: int = Field(default=20, ge=1, le=500)
    daily_risk_budget: float = Field(default=0.003, gt=0, le=0.1)
    max_position: float = Field(default=0.2, gt=0, le=1)
    max_exposure: float = Field(default=0.6, gt=0, le=1)
    stop_loss: float = Field(default=0.08, gt=0, lt=1)


def default_params() -> StrategyParams:
    configured = tomllib.loads((ROOT / "jevstock.toml").read_text(encoding="utf-8"))
    return StrategyParams.model_validate(configured.get("strategy", {}))


def empty_account(cash: str) -> dict:
    amount = fen(cash)
    if amount <= 0:
        raise ValueError("模拟资金必须为正数")
    return {"equity": amount, "available_cash": amount, "positions": [], "orders": []}


def market_features(snapshot: Snapshot, symbol: str, on: date, params: StrategyParams) -> dict:
    days = [d for d in snapshot.calendar if d <= on]
    needed = max(params.trend_window, params.volatility_window + 1)
    selected = days[-needed:]
    by_day = {b.date: b for b in snapshot.bars if b.symbol == symbol and b.date <= on}
    if len(selected) < needed or any(d not in by_day for d in selected):
        return {"ready": False, "reason": f"需要连续 {needed} 个交易日的预热行情"}
    rows = [by_day[d] for d in selected]
    if any(
        b.suspended is not False
        or not b.volume
        or b.special_treatment is not False
        or b.price_limit_exception is not False
        or b.corporate_action is not False
        for b in rows
    ):
        return {"ready": False, "reason": "指标窗口有停牌或尚不支持的历史市场状态"}
    closes = [float(b.close) for b in rows]
    returns = [b / a - 1 for a, b in pairwise(closes)]
    mean = sum(closes[-params.trend_window :]) / params.trend_window
    sigma = statistics.stdev(returns[-params.volatility_window :])
    return {
        "ready": True,
        "close": rows[-1].close,
        "mean": mean,
        "volatility": sigma,
        "trend_pass": closes[-1] > mean,
        "first_input_day": selected[0].isoformat(),
        "last_input_day": on.isoformat(),
    }


def _holding_lots(state: dict, symbol: str) -> list[dict]:
    # Ledger.state 按 rowid 倒序返回订单；反转后稳定按成交日排序保留同日的实际成交顺序。
    orders = [
        order
        for order in reversed(state.get("orders", []))
        if order.get("symbol") == symbol and order.get("state") == "filled"
    ]
    if any(
        not isinstance(order.get("filled_on"), str)
        or not order["filled_on"]
        or type(order.get("qty")) is not int
        or order["qty"] <= 0
        or order.get("side") not in {"buy", "sell"}
        for order in orders
    ):
        return []
    lots = deque()
    for order in sorted(orders, key=lambda item: item["filled_on"]):
        if order["side"] == "buy":
            try:
                provenance = json.loads(order.get("research_json") or "{}")
            except (TypeError, ValueError):
                return []
            if not isinstance(provenance, dict) or not isinstance(
                provenance.get("plan_id"), (str, type(None))
            ):
                return []
            lots.append(
                {
                    "qty": order["qty"],
                    "bought_on": order["filled_on"],
                    "plan_id": provenance.get("plan_id"),
                }
            )
        else:
            remaining = order["qty"]
            while remaining and lots:
                lot = lots[0]
                if lot["bought_on"] >= order["filled_on"]:
                    return []
                taken = min(remaining, lot["qty"])
                remaining -= taken
                lot["qty"] -= taken
                if not lot["qty"]:
                    lots.popleft()
            if remaining:
                return []
    position = next((p for p in state["positions"] if p["symbol"] == symbol), None)
    if position is None or sum(lot["qty"] for lot in lots) != position["qty"]:
        return []
    return list(lots)


def decide(
    snapshot: Snapshot,
    on: date,
    symbols: list[str],
    facts: list[EventFact],
    state: dict,
    params: StrategyParams,
    *,
    use_events: bool = True,
    buy_hold: bool = False,
) -> list[dict]:
    if (
        on not in snapshot.calendar
        or not symbols
        or not set(symbols) <= {c.symbol for c in snapshot.companies}
    ):
        raise ValueError("研究日期或证券池不在资料中")
    if state.get("day") and state["day"] != on.isoformat():
        raise ValueError("账户日期与决策截至日不一致")
    cutoff = datetime.combine(on, time(15), SHANGHAI)
    if any(f.research_as_of > on or datetime.fromisoformat(f.available_at) > cutoff for f in facts):
        raise ValueError("事件输入包含未来研究或尚不可见的公告")
    if snapshot.kind == "source" and any(f.origin != "live_models" for f in facts):
        raise ValueError("真实证券不能使用合成判定器产生的事件")
    rules = rules_for_day(on)
    available_cash = state["available_cash"]
    exposure = sum(p["market_value"] for p in state["positions"])
    # 未成交买单仍占用组合预算。不能把计划卖出所得提前当成现金。
    exposure += sum(
        o.get("frozen_cash", 0)
        for o in state.get("orders", [])
        if o["state"] == "open" and o["side"] == "buy"
    )
    capacity = max(0, int(state["equity"] * params.max_exposure) - exposure)
    positions = {p["symbol"]: p for p in state["positions"]}
    result = []
    for symbol in sorted(set(symbols)):
        own_facts = [f for f in facts if f.symbol == symbol]
        latest = latest_event_facts(own_facts)
        active = [f for f in latest if f.state == "active"]
        unresolved = any(f.state == "review" for f in latest)
        event = active[0] if len(active) == 1 and not unresolved else None
        feature = market_features(snapshot, symbol, on, params)
        position = positions.get(symbol)
        row = {
            "symbol": symbol,
            "as_of": on.isoformat(),
            "action": "hold" if position else "skip",
            "quantity": 0,
            "limit": None,
            "reasons": [],
            "features": feature,
            "event": event.model_dump(mode="json") if event else None,
        }
        result.append(row)
        if any(o["symbol"] == symbol and o["state"] == "open" for o in state.get("orders", [])):
            row["reasons"].append("已有待撮合委托，避免重复提交")
            continue
        bar = snapshot.bar(symbol, on)
        if (
            not bar
            or bar.suspended is not False
            or not bar.volume
            or bar.special_treatment is not False
            or bar.price_limit_exception is not False
            or bar.corporate_action is not False
        ):
            row["reasons"].append("当日行情缺失、停牌或市场规则不适用")
            continue
        low, high = price_band(fen(bar.close), rules)
        if position:
            if buy_hold:
                row["reasons"].append("买入持有基准不主动平仓，期末按实际持仓估值")
                continue
            terminal_by_plan = (
                {
                    f.plan_id: f
                    for f in latest
                    if f.plan_id is not None and f.state in {"completed", "terminated"}
                }
                if use_events
                else {}
            )
            lots = _holding_lots(state, symbol) if use_events else []
            event_quantity = 0
            for lot in lots:
                terminal = terminal_by_plan.get(lot["plan_id"])
                if terminal is None or lot["bought_on"] >= on.isoformat():
                    break
                event_quantity += lot["qty"]
            event_quantity = min(event_quantity, position["available"])
            if event_quantity != position["available"]:
                event_quantity = event_quantity // rules["lot"] * rules["lot"]
            stopped = position["market_value"] <= position["cost"] * (1 - params.stop_loss)
            trend_exit = feature["ready"] and not feature["trend_pass"]
            if event_quantity or stopped or trend_exit:
                row["reasons"] = (
                    (["持仓对应事件已结束"] if event_quantity else [])
                    + (["触发止损"] if stopped else [])
                    + (["趋势退出"] if trend_exit else [])
                )
                quantity = position["available"] if stopped or trend_exit else event_quantity
                if quantity > 0:
                    row.update(action="sell", quantity=quantity, limit=f"{Decimal(low) / 100:.2f}")
                    if event_quantity:
                        exit_events = {}
                        remaining = event_quantity
                        for lot in lots:
                            if remaining <= 0:
                                break
                            terminal = terminal_by_plan[lot["plan_id"]]
                            exit_events[terminal.plan_id] = terminal
                            remaining -= lot["qty"]
                        terminal = next(iter(exit_events.values()))
                        row["event"] = terminal.model_dump(mode="json")
                        row["exit_events"] = [f.model_dump(mode="json") for f in exit_events.values()]
                else:
                    row["reasons"].append("暂无可卖数量，继续受 T+1 和冻结约束")
            elif any(lot["plan_id"] in terminal_by_plan for lot in lots):
                row["reasons"].append("已结束事件的持仓受 T+1、整手或 FIFO 顺序约束，暂不卖出其他来源持仓")
            else:
                row["reasons"].append("尚未触发退出条件" if feature["ready"] else feature["reason"])
            continue
        if not feature["ready"] and not buy_hold:
            row["reasons"].append(feature["reason"])
            continue
        if use_events and not buy_hold:
            if event is None:
                if unresolved or len(active) > 1:
                    row["reasons"].append("事件待核验或同时存在多轮实施")
                elif latest:
                    # 已结束的事件依然有研究证据，只是不满足“仍在实施”的入场条件。
                    ended = max(latest, key=lambda fact: fact.available_at)
                    row["event"] = ended.model_dump(mode="json")
                    row["reasons"].append("已核验回购事件已结束，不满足仍在实施的入场条件")
                else:
                    row["reasons"].append("没有已核验的本轮实际执行事件")
                continue
            if event.disclosed_on < snapshot.calendar[0] and snapshot.disclosure_calendar is None:
                row["reasons"].append("旧公告缺完整披露日历，无法证明事件仍在有效期内")
                continue
            age = sum(
                event.available_at[:10] < d.isoformat() <= on.isoformat()
                for d in snapshot.visibility_calendar
            )
            if age > params.max_event_age:
                row["reasons"].append("事件超过策略有效期")
                continue
        if not buy_hold and not feature["trend_pass"]:
            row["reasons"].append("收盘价未通过均线趋势条件")
            continue
        sigma = feature.get("volatility", 0)
        if not buy_hold and (not math.isfinite(sigma) or sigma <= 0):
            row["reasons"].append("历史波动无法可靠估计")
            continue
        risk_budget = (
            state["equity"] / len(symbols)
            if buy_hold
            else (state["equity"] * params.daily_risk_budget / sigma)
        )
        budget = max(
            0, int(min(state["equity"] * params.max_position, risk_budget, capacity, available_cash))
        )
        qty = budget // high // rules["lot"] * rules["lot"]
        while qty > 0 and qty * high + sum(fees(qty * high, "buy", rules).values()) > budget:
            qty -= rules["lot"]
        if qty <= 0:
            row["reasons"].append("资金、风险预算或组合仓位上限不足以买入一手")
            continue
        reservation = qty * high + sum(fees(qty * high, "buy", rules).values())
        available_cash -= reservation
        capacity -= reservation
        row.update(
            action="buy",
            quantity=qty,
            limit=f"{Decimal(high) / 100:.2f}",
            target_budget_fen=budget,
            reserved_fen=reservation,
        )
        row["reasons"].append(
            "事件、趋势与风险条件通过" if use_events and not buy_hold else "价格或基准入场条件通过"
        )
    return result
