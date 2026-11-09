"""Contract tests use labelled artificial reports, never claim live model calls."""

import copy
from datetime import date

import pytest
from test_historical import historical_snapshot

from jevstock.strategies import completion_signal, simulate


def artificial_report(snapshot):
    doc = snapshot.announcements[-1]
    return {
        "id": "f" * 32,  # Valid format, deliberately artificial test report.
        "profile": "live",
        "status": "completed",
        "snapshot": {"sha256": snapshot.digest},
        "model_audit_available": True,
        "queries": [{"sql": "unit test placeholder"}],
        "model_calls": [{"stage": "slow", "success": True}],
        "task": {"as_of": "2024-06-14"},
        "events": [
            {
                "status": "已完成",
                "symbol": "600104",
                "update_id": doc.id,
                "available_at": doc.available_at(snapshot.calendar).isoformat(),
            }
        ],
    }


def test_strategy_waits_for_publication_and_applies_declared_holding_period(tmp_path):
    snapshot = historical_snapshot()
    signal = completion_signal(snapshot, artificial_report(snapshot))
    result = simulate(snapshot, tmp_path / "strategy.sqlite", "hold3", 100, signal=signal, holding_sessions=3)
    orders = sorted(result["orders"], key=lambda o: o["submitted_on"])
    assert [(o["submitted_on"], o["filled_on"]) for o in orders] == [
        ("2024-06-14", "2024-06-17"),
        ("2024-06-19", "2024-06-20"),
    ]
    assert all(x["total"] == 10000000 for x in result["equity_history"] if x["day"] <= "2024-06-14")
    assert result["pnl_fen"] == -1152 and result["fees_fen"] == 1052
    cash = simulate(snapshot, tmp_path / "cash.sqlite", "cash", 100, baseline="cash")
    assert cash["pnl_fen"] == 0 and cash["max_drawdown"] == 0 and not cash["orders"]


@pytest.mark.parametrize("corruption", ["future", "fixture", "snapshot", "source", "missing_model"])
def test_strategy_rejects_unverifiable_or_future_signal(corruption):
    snapshot = historical_snapshot()
    report = artificial_report(snapshot)
    if corruption == "future":
        report["task"]["as_of"] = "2024-06-13"
    elif corruption == "fixture":
        report["profile"] = "fixture"
    elif corruption == "snapshot":
        report["snapshot"]["sha256"] = "wrong"
    elif corruption == "source":
        report["events"][0]["update_id"] = "not-in-snapshot"
    else:
        report["model_calls"] = []
    with pytest.raises(ValueError):
        completion_signal(snapshot, report)


def test_late_research_cannot_be_backdated_to_announcement(tmp_path):
    snapshot = historical_snapshot()
    report = copy.deepcopy(artificial_report(snapshot))
    report["task"]["as_of"] = "2024-06-18"
    signal = completion_signal(snapshot, report)
    assert signal["day"] == "2024-06-18"
    result = simulate(snapshot, tmp_path / "late.sqlite", "hold2", 100, signal=signal, holding_sessions=2)
    assert next(o for o in result["orders"] if o["side"] == "buy")["filled_on"] == "2024-06-19"
    assert next(o for o in result["orders"] if o["side"] == "sell")["filled_on"] == "2024-06-21"
    signal["day"] = str(date(2024, 6, 24))
    with pytest.raises(ValueError, match="信号日期"):
        simulate(snapshot, tmp_path / "invalid.sqlite", "hold2", 100, signal=signal, holding_sessions=2)
