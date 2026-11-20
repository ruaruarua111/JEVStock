"""Audited case scope shared by announcement replay, trading and strategy comparison."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from hashlib import sha256

from .data import Snapshot
from .repurchase_replay import replay_announcements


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
    study: str = "multi-issuer-2024"
    trade: TradeSetup | None = None
    start_on_latest: bool = False


CASES = {
    "saic": Case(
        "上汽集团 · 第三轮回购",
        "600104",
        (date(2024, 6, 7), date(2024, 6, 13), date(2024, 6, 14)),
        "看完成公告什么时候可用，再用原始历史行情演示买入、交收和卖出。",
        "saic-plan-20230614",
        trade=TradeSetup(
            "saic-repurchase-2024", "saic-completion-20240613", date(2024, 6, 14), "15.00", "14.00"
        ),
    ),
    "wuxi-second": Case(
        "药明康德 · 2024 年第二轮回购",
        "603259",
        (date(2024, 5, 24), date(2024, 5, 27)),
        "核对第二轮的方案、进展和完成公告，再用两家来源核对过的日线模拟买卖。",
        "wuxi-second-plan",
        trade=TradeSetup(
            "wuxi-second-repurchase-2024", "wuxi-second-result", date(2024, 5, 27), "44.00", "40.00"
        ),
    ),
    "wuxi-third": Case(
        "药明康德 · 2024 年第三轮回购",
        "603259",
        (date(2024, 9, 27), date(2024, 9, 30)),
        "正文同时提到几轮回购，点开引用和排除原因，核对这份公告到底属于哪一轮。",
        "wuxi-third-plan",
    ),
    "haier": Case(
        "海尔智家 · 2025–2026 年回购方案",
        "600690",
        (date(2026, 3, 26), date(2026, 3, 30)),
        "看什么证据可以确定归属，以及缺少明确编号时，哪些候选需要保留给人工核验。",
        "haier-2026-plan",
        study="haier-2025-2026",
        start_on_latest=True,
    ),
}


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
    day = trade.signal_day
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
        or document.available_at(snapshot.calendar).date() != day
    ):
        raise ValueError("完成公告归属、完成状态或首次可见日与案例设置不符。")
    available = document.available_at(snapshot.calendar).isoformat()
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
