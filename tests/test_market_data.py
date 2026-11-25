"""Public display quotes are cached separately; fallback history still requires two sources."""

import json
from datetime import date, datetime, timedelta

import httpx
import pytest

from jevstock.collection import PublicCollector
from jevstock.data import SHANGHAI
from jevstock.market_data import QuoteBoard, reconcile_sina


def example():
    dates = [date(2026, 8, n) for n in (3, 4, 5)]
    left = [[str(d), "10", "10.10", "10.20", "9.90", "101"] for d in dates]
    right = [
        {"day": str(d), "open": "10", "close": "10.10", "high": "10.20", "low": "9.90", "volume": "10060"}
        for d in dates
    ]
    return dates, left, right


def test_sina_fallback_compares_prices_and_documented_lot_precision():
    dates, left, right = example()
    records = reconcile_sina(left, right, "600880", dates[1:], dates[0])
    assert len(records) == 2 and records[0]["volume"] == 10100
    assert records[0]["corporate_action"] is None
    assert records[0]["previous_close"] == "10.10"
    right[-1]["close"] = "10.11"
    with pytest.raises(ValueError, match="OHLC"):
        reconcile_sina(left, right, "600880", dates[1:], dates[0])
    right[-1]["close"], right[-1]["volume"] = "10.10", "10260"
    with pytest.raises(ValueError, match="成交量"):
        reconcile_sina(left, right, "600880", dates[1:], dates[0])


def test_stock_fallback_does_not_turn_unknown_market_flags_into_false(tmp_path, monkeypatch):
    dates, left, right = example()
    collector = PublicCollector(tmp_path)
    monkeypatch.setattr(collector, "tencent", lambda *_: left)

    def failed(*_):
        response = httpx.Response(500, request=httpx.Request("GET", "https://q.stock.sohu.com/hisHq"))
        response.raise_for_status()

    monkeypatch.setattr(collector, "sohu", failed)
    monkeypatch.setattr(collector, "request", lambda *_a, **_k: right)
    try:
        records = collector.quotes("600880", dates[1:], dates, {})
        assert records[0]["special_treatment"] is None
        assert collector.fallbacks[0]["status"] == 500 and collector.fallbacks[0]["symbol"] == "sh600880"
    finally:
        collector.close()


def test_public_quote_cache_has_source_time_no_boot_network_and_safe_failed_refresh(tmp_path):
    calls = []

    def source(request):
        calls.append(request)
        if len(calls) > 1:
            return httpx.Response(503)
        fields = [""] * 35
        fields[1:5] = ["合成报价公司", "600880", "10.10", "10.00"]
        fields[30] = (datetime.now(SHANGHAI) - timedelta(seconds=5)).strftime("%Y%m%d%H%M%S")
        return httpx.Response(200, content=('v_sh600880="' + "~".join(fields) + '";').encode("gb18030"))

    with httpx.Client(transport=httpx.MockTransport(source)) as client:
        board = QuoteBoard(tmp_path, client)
        board.spec["watchlist"] = ["600880"]
        assert board.get()["quotes"] == [] and not calls
        fresh = board.get(True)
        assert fresh["quotes"][0]["change_pct"] == 1.0 and fresh["source"].startswith("https://qt.gtimg.cn/")
        assert fresh["quotes"][0]["quoted_at"] and len(fresh["sha256"]) == 64
        assert board.get(True)["cached"] and len(calls) == 1
        saved = json.loads(board.path.read_text())
        saved["retrieved_at"] = (datetime.now(SHANGHAI) - timedelta(minutes=3)).isoformat()
        board.path.write_text(json.dumps(saved))
        stale = board.get(True)
        assert stale["stale"] and stale["quotes"] == fresh["quotes"] and stale["error"]


def test_public_quote_rejects_missing_or_wrong_security(tmp_path):
    with (
        httpx.Client(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, text='v_sh600880="wrong";'))
        ) as client,
        pytest.raises(ValueError, match="暂时无法获取"),
    ):
        QuoteBoard(tmp_path, client).get(True)
