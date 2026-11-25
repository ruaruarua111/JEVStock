"""Audited case scope shared by announcement replay, trading and strategy comparison."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from pathlib import Path

from .config import ROOT
from .data import Snapshot
from .repurchase_replay import replay_announcements

_PRESETS = json.loads((ROOT / "data/presets/cases.json").read_text(encoding="utf-8"))
DEFAULT_CASE = _PRESETS["default_case"]
DEFAULT_STUDY = _PRESETS["default_study"]
LEGACY_VIEWS = _PRESETS["legacy_views"]


@dataclass(frozen=True)
class TradeSetup:
    snapshot_id: str
    completion_id: str
    signal_day: date
    buy_limit: str
    sell_limit: str


@dataclass(frozen=True)
class Case:
    title: str
    symbol: str
    days: tuple[date, ...]
    purpose: str
    plan_id: str
    study: str = DEFAULT_STUDY
    trade: TradeSetup | None = None
    start_on_latest: bool = False
    title_en: str = ""
    previous_results: str | None = None


def load_cases(path: Path | None = None) -> dict[str, Case]:
    """演示输入由清单维护，新增预置案例不需要修改研究和交易算法。"""
    payload = json.loads((path or ROOT / "data/presets/cases.json").read_text(encoding="utf-8"))
    result = {}
    for key, item in payload["cases"].items():
        values = dict(item)
        values["days"] = tuple(date.fromisoformat(day) for day in values["days"])
        if values.get("trade"):
            trade = dict(values["trade"])
            trade["signal_day"] = date.fromisoformat(trade["signal_day"])
            values["trade"] = TradeSetup(**trade)
        if values.get("previous_results"):
            previous = Path(values["previous_results"])
            if previous.is_absolute() or ".." in previous.parts:
                raise ValueError("案例结果路径必须位于运行目录内")
        result[key] = Case(**values)
    return result


CASES = load_cases()


def case_signal(case: Case, snapshot: Snapshot) -> dict:
    """A source-backed event from actual replay, with the strategy/ledger provenance shape."""
    trade = case.trade
    if (
        trade is None
        or snapshot.kind != "source"
        or snapshot.id != trade.snapshot_id
        or [company.symbol for company in snapshot.companies] != [case.symbol]
        or {bar.date for bar in snapshot.bars} != set(snapshot.calendar)
        or any(
            bar.volume <= 0
            or bar.suspended
            or bar.special_treatment
            or bar.price_limit_exception
            or bar.corporate_action
            for bar in snapshot.bars
        )
    ):
        raise ValueError("完成公告和该案例的全段日线都必须匹配。")
    # 清单中的日期只是演示导航输入，信号日期必须由实际公告可见时间计算。
    source = next((doc for doc in snapshot.announcements if doc.id == trade.completion_id), None)
    if source is None or source.role != "update":
        raise ValueError("快照缺少所选完成公告")
    day = source.available_at(snapshot.visibility_calendar).date()
    if day not in snapshot.calendar or sum(on > day for on in snapshot.calendar) < 5:
        raise ValueError("完成公告之后需要足够交易日才能完成五种规则对照。")
    # 在案例设定的信号日重放公告，核对完成公告确实在当天首次可见。
    replay = replay_announcements(snapshot, day, [case.symbol])
    evidence = replay.updates.get(trade.completion_id)
    document = next((doc for doc in replay.visible if doc.id == trade.completion_id), None)
    if (
        evidence is None
        or evidence.status != "已完成"
        or not evidence.status_quote
        or (case.plan_id, trade.completion_id) not in replay.assigned
        or document is None
        or document.available_at(snapshot.visibility_calendar).date() != day
    ):
        raise ValueError("完成公告归属、完成状态或首次可见日与案例设置不符。")
    available = document.available_at(snapshot.visibility_calendar).isoformat()
    # 原文信号使用稳定的内容哈希，便于按同一证据和行情恢复策略结果。
    proof = sha256(
        f"{snapshot.digest}:{case.plan_id}:{document.id}:{document.sha256}:{available}".encode()
    ).hexdigest()
    return {
        "day": day.isoformat(),
        "symbol": case.symbol,
        "update_id": document.id,
        "available_at": available,
        "source_url": document.source_url,
        "research": {
            "run_id": proof[:32],
            "as_of": day.isoformat(),
            "snapshot_sha256": snapshot.digest,
            "evidence_type": "official_announcement",
            "update_id": document.id,
        },
    }
