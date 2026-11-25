import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest

from jevstock.trading import Ledger, TradingError, fees


def make_ledger(tmp_path, snapshot, cash="100000.00"):
    ledger = Ledger(tmp_path / "trades.sqlite", snapshot)
    return ledger, ledger.create_account("test", date(2026, 10, 14), cash)


def test_reference_quote_is_read_only_and_matches_order_validation(tmp_path, snapshot):
    ledger, account = make_ledger(tmp_path, snapshot)
    before = ledger.state(account)
    quote = ledger.quote(account, "600100")
    assert quote["close_fen"] == 1026 and quote["lower_fen"] == 923 and quote["upper_fen"] == 1129
    assert ledger.state(account) == before
    with pytest.raises(TradingError, match="9.23 至 11.29"):
        ledger.submit(account, "600100", "buy", 100, "11.30", "out-of-band")
    ledger.submit(account, "600100", "buy", 100, "11.29", "upper-bound")
    last = ledger.create_account("last", snapshot.calendar[-1], "100000.00")
    blocked = ledger.quote(last, "600100")
    assert not blocked["can_submit"] and blocked["lower_fen"] is None
    assert "下一交易日" in blocked["reason"]


@pytest.mark.parametrize(
    "qty,price,side",
    [
        (99, "10.00", "buy"),
        (0, "10.00", "buy"),
        (100, "0", "buy"),
        (100, "10.001", "buy"),
        (100, "20.00", "buy"),
        (100, "10.00", "sell"),
        (True, "10.00", "buy"),
        (100, "NaN", "buy"),
    ],
)
def test_reject_invalid_orders_atomically(tmp_path, snapshot, qty, price, side):
    ledger, account = make_ledger(tmp_path, snapshot)
    before = ledger.state(account)
    with pytest.raises(TradingError):
        ledger.submit(account, "600100", side, qty, price, "bad")
    assert ledger.state(account) == before


def test_cash_reservations_cancel_and_conflicting_idempotency(tmp_path, snapshot):
    ledger, account = make_ledger(tmp_path, snapshot, "2000.00")
    order = ledger.submit(account, "600100", "buy", 100, "11.00", "one")
    assert ledger.state(account)["frozen_cash"] == 110501
    with pytest.raises(TradingError, match="现金不足"):
        ledger.submit(account, "600100", "buy", 100, "11.00", "two")
    with pytest.raises(TradingError, match="幂等"):
        ledger.submit(account, "600100", "buy", 200, "11.00", "one")
    ledger.cancel(account, order["id"])
    ledger.cancel(account, order["id"])
    assert ledger.state(account)["available_cash"] == 200000


def test_parallel_duplicate_submission_is_one_order(tmp_path, snapshot):
    ledger, account = make_ledger(tmp_path, snapshot)
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(
            pool.map(lambda _: ledger.submit(account, "600100", "buy", 100, "11.00", "same"), range(8))
        )
    assert len({r["id"] for r in rows}) == 1
    assert len(ledger.state(account)["orders"]) == 1


def test_limit_miss_expires_and_releases_cash(tmp_path, snapshot):
    ledger, account = make_ledger(tmp_path, snapshot)
    ledger.submit(account, "600100", "buy", 100, "10.00", "low")
    result = ledger.advance(account, "next")
    assert result["orders"][0]["state"] == "expired"
    state = ledger.state(account)
    assert state["cash"] == state["initial_cash"] and state["frozen_cash"] == 0


def test_fee_assumptions_are_exact_and_separate():
    assert fees(10000000, "buy") == {"commission": 3000, "stamp": 0, "transfer": 100}
    assert fees(10000000, "sell") == {"commission": 3000, "stamp": 5000, "transfer": 100}
    assert fees(100000, "buy") == {"commission": 500, "stamp": 0, "transfer": 1}


def test_missing_held_mark_rolls_back_clock_and_fills(tmp_path, snapshot):
    broken = snapshot.model_copy(
        update={
            "bars": [b for b in snapshot.bars if not (b.symbol == "600100" and b.date == date(2026, 10, 16))]
        }
    )
    ledger, account = make_ledger(tmp_path, broken)
    ledger.submit(account, "600100", "buy", 100, "11.00", "buy")
    ledger.advance(account, "fill")
    ledger.submit(account, "600101", "buy", 100, "16.00", "second")
    before = ledger.state(account)
    with pytest.raises(TradingError, match="估值行情"):
        ledger.advance(account, "missing")
    assert ledger.state(account) == before


@pytest.mark.parametrize(
    "flag", ["suspended", "special_treatment", "price_limit_exception", "corporate_action"]
)
def test_unsupported_next_day_never_fills(tmp_path, snapshot, flag):
    changed = snapshot.model_copy(
        update={
            "bars": [
                b.model_copy(update={flag: True})
                if b.symbol == "600100" and b.date == date(2026, 10, 15)
                else b
                for b in snapshot.bars
            ]
        }
    )
    ledger, account = make_ledger(tmp_path, changed)
    ledger.submit(account, "600100", "buy", 100, "11.00", "buy")
    assert ledger.advance(account, "next")["orders"][0]["state"] == "expired"


@pytest.mark.parametrize(
    "flag", ["suspended", "special_treatment", "price_limit_exception", "corporate_action"]
)
@pytest.mark.parametrize("side,quantity", [("buy", 100), ("sell", 100), ("sell", 200)])
def test_unknown_execution_state_rolls_back_buys_and_partial_or_full_sells(
    tmp_path, snapshot, flag, side, quantity
):
    raw = snapshot.model_dump()
    for bar in raw["bars"]:
        if bar["symbol"] == "600100" and bar["date"] == date(2026, 10, 19):
            bar[flag] = None
    changed = type(snapshot).model_validate(raw)
    ledger, account = make_ledger(tmp_path, changed)
    ledger.submit(account, "600100", "buy", 200, "11.00", "initial-buy")
    ledger.advance(account, "fill-initial")
    ledger.advance(account, "settle-initial")
    other_quote = ledger.quote(account, "600101")
    ledger.submit(account, "600101", "buy", 100, f"{other_quote['upper_fen'] / 100:.2f}", "first-fill")
    quote = ledger.quote(account, "600100")
    limit = quote["upper_fen"] if side == "buy" else quote["lower_fen"]
    ledger.submit(account, "600100", side, quantity, f"{limit / 100:.2f}", "unknown-fill")
    before = ledger.state(account)
    with pytest.raises(TradingError, match="未核验"):
        ledger.advance(account, "unknown-session")
    assert ledger.state(account) == before
    assert Ledger(ledger.path, changed).state(account) == before


def test_snapshot_cannot_change_under_account(tmp_path, snapshot):
    ledger, account = make_ledger(tmp_path, snapshot)
    incompatible = Ledger(ledger.path, snapshot.model_copy(update={"id": "another-version"}))
    with pytest.raises(TradingError, match="快照已改变"):
        incompatible.state(account)


def test_research_provenance_persists_and_future_rejection_is_atomic(tmp_path, snapshot):
    ledger, account = make_ledger(tmp_path, snapshot)
    context = {"run_id": "a" * 32, "snapshot_sha256": snapshot.digest, "as_of": "2026-10-15"}
    before = ledger.state(account)
    with pytest.raises(TradingError, match="晚于"):
        ledger.submit(account, "600100", "buy", 100, "11.00", "future", context)
    assert ledger.state(account) == before
    context["as_of"] = "2026-10-14"
    order = ledger.submit(account, "600100", "buy", 100, "11.00", "linked", context)
    restored = Ledger(ledger.path, snapshot).state(account)
    assert json.loads(restored["orders"][0]["research_json"]) == context
    assert ledger.submit(account, "600100", "buy", 100, "11.00", "linked", context)["id"] == order["id"]


def test_sell_reservation_and_failures_leave_ledger_unchanged(tmp_path, snapshot):
    ledger, account = make_ledger(tmp_path, snapshot, "2000.00")
    buy = ledger.submit(account, "600100", "buy", 100, "11.00", "buy")
    before = ledger.state(account)
    with pytest.raises(TradingError, match="现金不足"):
        ledger.submit(account, "600100", "buy", 100, "11.00", "too-much")
    assert ledger.state(account) == before
    ledger.advance(account, "fill")
    bought = ledger.state(account)
    # 10.11 next-open * 1.0005 -> 10.12; commission 5.00, transfer .01.
    assert bought["cash"] == 200000 - 101200 - 501
    assert bought["positions"][0]["cost"] == 101701
    assert bought["frozen_cash"] == 0 and bought["orders"][0]["id"] == buy["id"]
    with pytest.raises(TradingError, match=r"T\+1"):
        ledger.submit(account, "600100", "sell", 100, "10.00", "same-day")
    assert ledger.state(account) == bought
    ledger.advance(account, "settle")
    sell = ledger.submit(account, "600100", "sell", 100, "10.00", "sell")
    reserved = ledger.state(account)
    assert reserved["positions"][0]["available"] == 0
    assert reserved["positions"][0]["frozen_qty"] == 100
    with pytest.raises(TradingError, match="持仓不足"):
        ledger.submit(account, "600100", "sell", 100, "10.00", "over-sell")
    assert ledger.state(account) == reserved
    ledger.cancel(account, sell["id"])
    assert ledger.state(account)["positions"][0]["available"] == 100
    assert ledger.state(account)["positions"][0]["frozen_qty"] == 0
