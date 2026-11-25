"""New companies, changing inputs, temporal isolation and real ledger execution."""

from __future__ import annotations

import hashlib
from datetime import date, timedelta
from decimal import Decimal

import pytest

from jevstock.backtesting import run_backtest
from jevstock.data import Announcement, Bar, Company, Snapshot
from jevstock.decisions import StrategyParams, decide, empty_account
from jevstock.events import EventFact, explicit_numbers
from jevstock.trading import Ledger, TradingError


def new_company_market() -> Snapshot:
    days = [date(2026, 8, 3) + timedelta(days=i) for i in range(48)]
    days = [d for d in days if d.weekday() < 5]
    companies = [Company(symbol=f"60088{i}", name=f"未登记合成公司{i}") for i in range(2)]
    bars = []
    for offset, company in enumerate(companies):
        previous = Decimal(10 + offset * 10)
        for index, day in enumerate(days):
            close = (
                Decimal(10 + offset * 10)
                + Decimal(index) * Decimal(".08")
                + (Decimal(".03") if index % 2 else 0)
            )
            bars.append(
                Bar(
                    symbol=company.symbol,
                    date=day,
                    open=f"{close:.2f}",
                    high=f"{close + Decimal('.03'):.2f}",
                    low=f"{close - Decimal('.03'):.2f}",
                    close=f"{close:.2f}",
                    previous_close=f"{previous:.2f}",
                    volume=1000000,
                )
            )
            previous = close
    return Snapshot(
        id="new-company-synthetic",
        kind="synthetic",
        description="人工构造的泛化测试",
        source_note="虚构数据，不能解释为真实公司或策略效果",
        calendar=days,
        companies=companies,
        announcements=[],
        bars=bars,
    )


def active_fact(snap, day=None):
    published = day or snap.calendar[8]
    return EventFact(
        symbol=snap.companies[0].symbol,
        plan_id="new-plan",
        update_id="new-progress",
        state="active",
        available_at=f"{published}T08:00:00+08:00",
        disclosed_on=published,
        research_as_of=published,
        research_id="f" * 32,
        origin="fixture_models",
        evidence_url="fixture://new-progress",
        evidence_quote="人工已执行事件，仅供测试",
    )


def test_new_company_decisions_respond_to_events_and_cash():
    snap = new_company_market()
    on = snap.calendar[12]
    params = StrategyParams(trend_window=3, volatility_window=3)
    row = decide(snap, on, [snap.companies[0].symbol], [active_fact(snap)], empty_account("100000"), params)[
        0
    ]
    assert row["action"] == "buy" and row["quantity"] > 100
    no_facts = decide(snap, on, [row["symbol"]], [], empty_account("100000"), params)[0]
    assert no_facts["action"] == "skip"
    ended = active_fact(snap).model_copy(update={"state": "completed"})
    finished = decide(snap, on, [row["symbol"]], [ended], empty_account("100000"), params)[0]
    assert finished["action"] == "skip" and finished["quantity"] == 0
    assert finished["event"]["state"] == "completed" and "已结束" in finished["reasons"][0]
    small = decide(snap, on, [row["symbol"]], [active_fact(snap)], empty_account("1000"), params)[0]
    assert small["quantity"] < row["quantity"]


def test_newer_unknown_update_blocks_stale_active_state():
    snap = new_company_market()
    active = active_fact(snap)
    pending = active.model_copy(
        update={
            "plan_id": None,
            "update_id": "unassigned",
            "state": "review",
            "available_at": f"{snap.calendar[10]}T08:00:00+08:00",
            "disclosed_on": snap.calendar[10],
        }
    )
    row = decide(
        snap, snap.calendar[12], [active.symbol], [active, pending], empty_account("100000"), StrategyParams()
    )[0]
    assert row["action"] == "skip" and any("核验" in x for x in row["reasons"])


def test_future_inputs_are_rejected_and_future_prices_do_not_affect_today():
    snap = new_company_market()
    on = snap.calendar[12]
    args = ([snap.companies[0].symbol], [active_fact(snap)], empty_account("100000"), StrategyParams())
    before = decide(snap, on, *args)
    mutated = snap.model_copy(
        update={"bars": [b if b.date <= on else b.model_copy(update={"close": "999.00"}) for b in snap.bars]}
    )
    assert decide(mutated, on, *args) == before
    future = active_fact(snap, snap.calendar[13])
    with pytest.raises(ValueError, match="未来"):
        decide(snap, on, [future.symbol], [future], empty_account("100000"), StrategyParams())


def test_portfolio_cash_and_exposure_are_shared_across_symbols():
    snap = new_company_market()
    state = empty_account("100000")
    params = StrategyParams(max_position=0.8, max_exposure=0.3)
    rows = decide(
        snap, snap.calendar[12], [c.symbol for c in snap.companies], [], state, params, use_events=False
    )
    assert sum(r.get("reserved_fen", 0) for r in rows) <= state["equity"] * params.max_exposure
    assert all(r["quantity"] % 100 == 0 for r in rows)


def test_higher_volatility_reduces_risk_budgeted_quantity():
    snap = new_company_market()
    on = snap.calendar[12]
    params = StrategyParams(
        trend_window=3, volatility_window=3, max_position=1, max_exposure=1, daily_risk_budget=0.0001
    )
    normal = decide(
        snap, on, [snap.companies[0].symbol], [], empty_account("100000"), params, use_events=False
    )[0]
    changed = snap.model_copy(
        update={
            "bars": [
                b.model_copy(update={"close": "9.00"}) if b.date == snap.calendar[11] else b
                for b in snap.bars
            ]
        }
    )
    volatile = decide(
        changed, on, [snap.companies[0].symbol], [], empty_account("100000"), params, use_events=False
    )[0]
    assert normal["features"]["volatility"] < volatile["features"]["volatility"]
    assert normal["quantity"] > volatile["quantity"]


def test_unknown_market_flags_cannot_be_traded(tmp_path):
    snap = new_company_market()
    on = snap.calendar[12]
    symbol = snap.companies[0].symbol
    changed = snap.model_copy(
        update={
            "bars": [
                b.model_copy(update={"special_treatment": None}) if b.date == on else b for b in snap.bars
            ]
        }
    )
    ledger = Ledger(tmp_path / "unknown.sqlite", changed)
    account = ledger.create_account("unknown", on)
    with pytest.raises(TradingError, match="未核验"):
        ledger.submit(account, symbol, "buy", 100, changed.bar(symbol, on).close, "unknown")


def test_stale_account_version_is_checked_inside_order_transaction(tmp_path):
    snap = new_company_market()
    ledger = Ledger(tmp_path / "version.sqlite", snap)
    on, symbol = snap.calendar[12], snap.companies[0].symbol
    account = ledger.create_account("version", on)
    state = ledger.state(account)
    first = ledger.submit(
        account,
        symbol,
        "buy",
        100,
        snap.bar(symbol, on).close,
        "first",
        expected_day=state["day"],
        expected_version=state["version"],
    )
    assert (
        ledger.submit(
            account,
            symbol,
            "buy",
            100,
            snap.bar(symbol, on).close,
            "first",
            expected_day=state["day"],
            expected_version=state["version"],
        )["id"]
        == first["id"]
    )
    with pytest.raises(TradingError, match="状态已变化"):
        ledger.submit(
            account,
            symbol,
            "buy",
            100,
            snap.bar(symbol, on).close,
            "second",
            expected_day=state["day"],
            expected_version=state["version"],
        )


def test_backtest_computes_decisions_fills_differences_and_open_positions(tmp_path):
    snap = new_company_market()
    first = active_fact(snap)

    def events_at(day):
        if day < snap.calendar[8]:
            return []
        if day >= snap.calendar[17]:
            return [
                first.model_copy(
                    update={
                        "state": "completed",
                        "update_id": "complete",
                        "available_at": f"{snap.calendar[17]}T08:00:00+08:00",
                        "disclosed_on": snap.calendar[17],
                        "research_as_of": snap.calendar[17],
                    }
                )
            ]
        return [first]

    result = run_backtest(
        snap,
        tmp_path / ("a" * 32),
        [c.symbol for c in snap.companies],
        snap.calendar[6],
        snap.calendar[22],
        "100000",
        StrategyParams(),
        events_at,
    )
    groups = {g["group"]: g for g in result["groups"]}
    assert set(groups) == {"events", "price", "buy_hold", "cash"}
    assert groups["cash"]["pnl_fen"] == 0 and groups["cash"]["filled_orders"] == 0
    assert groups["events"]["filled_orders"] >= 2 and groups["events"]["fees_fen"] > 0
    assert groups["buy_hold"]["open_positions"] and result["differences"]
    assert groups["events"]["equity_history"][0]["total"] == 10000000
    assert all(d["as_of"] >= str(snap.calendar[6]) for d in groups["events"]["decisions"])


def test_legacy_hash_and_separate_disclosure_calendar():
    snap = new_company_market()
    assert (
        snap.digest
        == hashlib.sha256(
            snap.model_dump_json(exclude={"disclosure_calendar", "data_issues"}).encode()
        ).hexdigest()
    )
    old = Announcement(
        id="old",
        symbol=snap.companies[0].symbol,
        role="plan",
        title="旧方案",
        published_at="2026-07-30",
        precision="day",
        text="合成旧方案",
        source_url="fixture://old",
    )
    raw = snap.model_dump()
    raw.update(
        announcements=[old],
        disclosure_calendar=[date(2026, 7, 29), date(2026, 7, 30), date(2026, 7, 31), *snap.calendar],
    )
    complete = Snapshot.model_validate(raw)
    assert old.available_at(complete.visibility_calendar).date() == date(2026, 7, 31)
    assert old.available_at(complete.calendar).date() == snap.calendar[0]


def test_numbers_require_explicit_unique_executed_evidence():
    good = explicit_numbers("本次累计回购公司股份 10 万股，累计使用资金 120 万元。")
    assert good["shares"] == 100000 and good["amount_fen"] == 120000000
    assert explicit_numbers("拟回购股份10万股，使用资金总额不超过120万元。")["amount_fen"] is None


def test_exit_uses_the_event_attached_to_the_actual_holding(tmp_path):
    snapshot = new_company_market()
    fact = active_fact(snapshot)
    ledger = Ledger(tmp_path / "holding-event.sqlite", snapshot)
    on = snapshot.calendar[12]
    account = ledger.create_account("event lineage", on)
    limit = f"{Decimal(snapshot.bar(fact.symbol, on).close) * Decimal('1.1'):.2f}"
    ledger.submit(
        account,
        fact.symbol,
        "buy",
        100,
        limit,
        "enter",
        research={
            "run_id": fact.research_id,
            "as_of": str(on),
            "snapshot_sha256": snapshot.digest,
            "plan_id": fact.plan_id,
        },
    )
    ledger.advance(account, "first-open")
    ledger.advance(account, "settled")
    state = ledger.state(account)
    day = date.fromisoformat(state["day"])
    terminal = fact.model_copy(
        update={
            "state": "completed",
            "update_id": "done",
            "available_at": f"{day}T08:00:00+08:00",
            "research_as_of": day,
            "disclosed_on": day,
        }
    )
    unrelated = terminal.model_copy(update={"plan_id": "another-round"})
    held = decide(snapshot, day, [fact.symbol], [fact, unrelated], state, StrategyParams())[0]
    assert held["action"] == "hold"
    exit_row = decide(snapshot, day, [fact.symbol], [fact, terminal], state, StrategyParams())[0]
    assert exit_row["action"] == "sell" and exit_row["quantity"] == 100
    assert exit_row["event"]["plan_id"] == fact.plan_id
