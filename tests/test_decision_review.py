"""AI review may veto a rule entry, never expand its financial authority."""

import copy
import json
from datetime import date

import httpx
import jsonschema
import pytest
from test_decisions import active_fact, new_company_market

from jevstock.backtesting import run_backtest
from jevstock.config import Settings
from jevstock.decision_review import EntryReviewer, apply_entry_reviews
from jevstock.decisions import StrategyParams, decide, empty_account


def candidate():
    snap = new_company_market()
    row = decide(
        snap,
        snap.calendar[12],
        ["600880"],
        [active_fact(snap)],
        empty_account("100000"),
        StrategyParams(trend_window=3, volatility_window=3),
    )[0]
    assert row["action"] == "buy"
    return row


def answer(allow=True, **changes):
    return {
        "reviews": [
            {
                "symbol": "600880",
                "allow_entry": allow,
                "evidence_ids": ["new-progress"],
                "reason": "仅根据当时已公开的实施证据",
                **changes,
            }
        ]
    }


def test_entry_review_preserves_rule_sizing_and_does_not_touch_exits():
    buy = candidate()
    sell = copy.deepcopy(buy)
    sell.update(symbol="600881", action="sell")
    approved = apply_entry_reviews([buy, sell], answer())
    assert (approved[0]["quantity"], approved[0]["limit"], approved[0]["reserved_fen"]) == (
        buy["quantity"],
        buy["limit"],
        buy["reserved_fen"],
    )
    assert approved[1] == sell and "ai_review" not in buy
    deferred = apply_entry_reviews([buy, sell], answer(False))
    assert deferred[0]["action"] == "skip" and deferred[0]["quantity"] == 0 and deferred[0]["limit"] is None
    assert deferred[0]["reserved_fen"] == 0 and deferred[0]["rule_candidate"]["quantity"] == buy["quantity"]
    assert deferred[1] == sell


@pytest.mark.parametrize(
    "bad",
    [
        {"reviews": []},
        answer(symbol="600999"),
        answer(evidence_ids=["future-document"]),
        answer(evidence_ids=["new-plan"]),
        answer(quantity=999999),
        {"reviews": answer()["reviews"] * 2},
    ],
)
def test_entry_review_rejects_missing_fabricated_or_expanded_answers(bad):
    with pytest.raises((ValueError, jsonschema.ValidationError)):
        apply_entry_reviews([candidate()], bad)


def test_reviewer_only_sends_time_bounded_rule_candidates_and_records_calls(tmp_path):
    (tmp_path / "runtime").mkdir()
    (tmp_path / "runtime/local-token").write_text("internal-token")
    original = candidate()
    inspected = []

    def source(request):
        body = json.loads(request.content)
        assert request.headers["Authorization"] == "Bearer internal-token"
        assert request.url.path == "/reviews/entries"
        item = body["items"][0]
        assert item["features"]["last_input_day"] <= item["as_of"]
        assert date.fromisoformat(item["event"]["research_as_of"]) <= date.fromisoformat(item["as_of"])
        assert "labels" not in item and "future_return" not in item
        inspected.append(item)
        return httpx.Response(
            200,
            json={
                "value": answer(False),
                "model": "test-flash",
                "usage": {"input_tokens": 7},
                "elapsed_ms": 5,
            },
        )

    reviewer = EntryReviewer(Settings(root=tmp_path), transport=httpx.MockTransport(source))
    result = reviewer([original])
    assert result[0]["action"] == "skip" and len(inspected) == len(reviewer.calls) == 1
    assert reviewer.calls[0]["model"] == "test-flash" and len(reviewer.calls[0]["input_sha256"]) == 64
    assert reviewer([{**original, "action": "sell"}])[0]["action"] == "sell"
    assert len(inspected) == 1


def test_ai_backtest_is_an_independent_fifth_group_with_identical_rule_baseline(tmp_path):
    snap = new_company_market()
    start, end = snap.calendar[12], snap.calendar[16]
    params = StrategyParams(trend_window=3, volatility_window=3)
    events = lambda _: [active_fact(snap)]

    def veto(rows):
        candidates = [r for r in rows if r["action"] == "buy"]
        return (
            apply_entry_reviews(
                rows,
                {
                    "reviews": [
                        {
                            "symbol": r["symbol"],
                            "allow_entry": False,
                            "reason": "test defer",
                            "evidence_ids": ["new-progress"],
                        }
                        for r in candidates
                    ]
                },
            )
            if candidates
            else rows
        )

    baseline = run_backtest(snap, tmp_path / "baseline", ["600880"], start, end, "100000", params, events)
    filtered = run_backtest(
        snap, tmp_path / "filtered", ["600880"], start, end, "100000", params, events, entry_review=veto
    )
    groups = {g["group"]: g for g in filtered["groups"]}
    assert set(groups) == {"ai_events", "events", "price", "buy_hold", "cash"}
    assert groups["ai_events"]["filled_orders"] == 0 and groups["events"]["filled_orders"] > 0
    for previous in baseline["groups"]:
        current = groups[previous["group"]]
        for field in ("equity_fen", "fees_fen", "filled_orders", "pnl_fen"):
            assert current[field] == previous[field]
        assert [{k: v for k, v in row.items() if k != "account"} for row in current["equity_history"]] == [
            {k: v for k, v in row.items() if k != "account"} for row in previous["equity_history"]
        ]
    assert filtered["ai_differences"] and filtered["differences"] == baseline["differences"]
