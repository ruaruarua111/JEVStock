"""Synthetic provider payloads test ingestion rules; they are not demo market data."""

import copy
import json
from datetime import date

import pytest

from jevstock.catalog import default_research_day, snapshot_catalog, visible_prices
from jevstock.data import Announcement, Snapshot, write_snapshot
from jevstock.historical import reconcile_quotes, trading_calendar
from jevstock.trading import Ledger, TradingError


def payloads():
    days = [date(2024, 5, 24), *trading_calendar()]
    left = [[str(d), "10.00", "10.00", "10.10", "9.90", "1000"] for d in days]
    right = [[str(d), "10.00", "10.00", "0.00", "0%", "9.90", "10.10", "1000", "100.00"] for d in days]
    return {"code": 0, "data": {"sh600104": {"day": left, "qt": {"future": "9999"}}}}, [
        {"status": 0, "code": "cn_600104", "hq": right}
    ]


def test_two_sources_calendar_volume_and_no_current_quote():
    left, right = payloads()
    bars, receipt = reconcile_quotes(left, right)
    assert len(bars) == 19 and receipt["compared_rows"] == 20
    assert bars[0]["previous_close"] == "10.00" and bars[0]["volume"] == 100000
    assert "2024-06-10" not in [b["date"] for b in bars]
    assert all("9999" not in json.dumps(b) for b in bars)


@pytest.mark.parametrize("change", ["ohlc", "missing_day", "previous_close", "volume", "amount", "symbol"])
def test_corrupted_provider_data_is_rejected(change):
    left, right = payloads()
    if change == "ohlc":
        right[0]["hq"][1][1] = "10.01"
    elif change == "missing_day":
        left["data"]["sh600104"]["day"].pop()
    elif change == "previous_close":
        right[0]["hq"][1][3] = "1.00"
    elif change == "volume":
        right[0]["hq"][1][7] = "100000"
    elif change == "amount":
        right[0]["hq"][1][8] = "10000"
    else:
        right[0]["code"] = "cn_600105"
    with pytest.raises(ValueError):
        reconcile_quotes(left, right)


def historical_snapshot():
    bars, _ = reconcile_quotes(*payloads())
    docs = [
        Announcement(
            id=id,
            symbol="600104",
            role=role,
            title="测试数据，不是真实公告",
            text="测试原文",
            published_at=published,
            precision="day",
            source_url="https://example.com/test.pdf",
        )
        for id, role, published in [
            ("plan", "plan", "2023-06-14"),
            ("progress", "update", "2024-06-04"),
            ("completion", "update", "2024-06-13"),
        ]
    ]
    return Snapshot(
        id="source-contract-test",
        kind="source",
        description="测试",
        source_note="非行情",
        calendar=trading_calendar(),
        companies=[{"symbol": "600104", "name": "测试"}],
        announcements=docs,
        bars=bars,
    )


def test_source_preferred_catalog_and_publication_cutoff(tmp_path, snapshot):
    source = historical_snapshot()
    write_snapshot(snapshot, tmp_path / "data/demo/snapshot.json")
    write_snapshot(source, tmp_path / "data/local/source.json")
    (tmp_path / "data/local/invalid.json").write_text("{}")
    entries, errors = snapshot_catalog(tmp_path)
    assert entries[0][1].digest == source.digest and len(errors) == 1
    assert default_research_day(source) == date(2024, 6, 14)
    assert [a.id for a in source.visible_documents(date(2024, 6, 13), ["600104"])] == ["plan", "progress"]
    assert len(source.visible_documents(date(2024, 6, 14), ["600104"])) == 3
    prices = visible_prices(source, date(2024, 6, 7))
    assert prices and max(p["日期"] for p in prices) == date(2024, 6, 7)


def test_historical_account_uses_own_rule_version_and_rolls_back_outside_window(tmp_path):
    data = historical_snapshot().model_dump(mode="json")
    data["calendar"].append("2024-06-24")  # Unsupported extension of the reviewed window.
    source = Snapshot.model_validate(data)
    ledger = Ledger(tmp_path / "account.sqlite", source)
    account = ledger.create_account("historical test", date(2024, 6, 14))
    assert json.loads(ledger.state(account)["rules"])["version"] == "sse-main-2024-06-paper-v1"
    with pytest.raises(TradingError):
        ledger.create_account("outside rules", date(2024, 6, 24))
    ledger.submit(account, "600104", "buy", 100, "10.50", "buy")
    ledger.advance(account, "to17")
    before = copy.deepcopy(ledger.state(account))
    with pytest.raises(TradingError, match="T\\+1"):
        ledger.submit(account, "600104", "sell", 100, "10.00", "tplus1")
    assert ledger.state(account) == before
    ledger.advance(account, "to18")
    ledger.submit(account, "600104", "sell", 100, "9.50", "sell")
    ledger.advance(account, "to19")
    # Half-up cent rounding: 10.005 -> 10.01 buy; 9.995 -> 10.00 sell.
    assert ledger.state(account)["cash"] == 9998848  # 1001 + 5.01 out; 1000 - 5.51 in.
    ledger.advance(account, "to20")
    ledger.advance(account, "to21")
    before = ledger.state(account)
    with pytest.raises(TradingError, match="规则"):
        ledger.advance(account, "unsupported")
    assert ledger.state(account) == before
