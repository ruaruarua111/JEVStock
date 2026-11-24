"""Collection boundaries without requiring public network access in pytest."""

import json
from datetime import date, datetime
from urllib.parse import parse_qs

import httpx
import pytest

from jevstock.collection import CollectionRequest, PublicCollector
from jevstock.data import SHANGHAI, Announcement
from jevstock.repository import dataset_summary


def test_directory_pagination_count_and_scope_are_checked(tmp_path):
    requested = []

    def source(request):
        page = int(parse_qs(request.content.decode())["pageNum"][0])
        requested.append(page)
        rows = [
            {"announcementId": str(i), "secCode": "600880", "announcementTime": i}
            for i in ([1, 2] if page == 1 else [3])
        ]
        return httpx.Response(200, json={"announcements": rows, "totalAnnouncement": 3, "hasMore": page == 1})

    with httpx.Client(transport=httpx.MockTransport(source)) as client:
        collector = PublicCollector(tmp_path, client)
        collector.spec["query_page_size"] = 2
        rows = collector.notices("600880", "test-org", date(2026, 8, 3), date(2026, 8, 10))
        assert len(rows) == 3 and requested == [1, 2]
        assert collector.sources[0]["query"]["stock"] == "600880,test-org"
        collector.spec["max_documents"] = 2
        with pytest.raises(ValueError, match="上限"):
            collector.notices("600880", "test-org", date(2026, 8, 3), date(2026, 8, 10))


def test_only_consumed_quotes_are_reconciled_and_unknown_flags_remain_null(tmp_path, monkeypatch):
    collector = PublicCollector(tmp_path)
    days = [date(2026, 8, n) for n in range(3, 7)]
    left = [[str(d), "10", "10", "11", "9", "100"] for d in days]
    right = [[str(d), "10", "10", "0", "0%", "9", "11", "100", "10", "-"] for d in days]
    right[0][7] = "99"  # 下载缓冲行在消费区间外，不影响选定输入。
    monkeypatch.setattr(collector, "tencent", lambda *_: left)
    monkeypatch.setattr(collector, "sohu", lambda *_: right)
    try:
        bars = collector.quotes("600880", days[2:], days, {})
        assert len(bars) == 2 and bars[0]["volume"] == 10000
        assert bars[0]["corporate_action"] is None
        right[-1][2] = "10.01"
        with pytest.raises(ValueError, match="不一致"):
            collector.quotes("600880", days[2:], days, {})
    finally:
        collector.close()


def test_quote_failure_preserves_disclosures_as_explicit_partial_data(tmp_path, monkeypatch):
    collector = PublicCollector(tmp_path)
    days = [date(2026, 8, n) for n in range(3, 8)]
    notice = {
        "announcementId": "plan",
        "announcementTime": int(datetime(2026, 8, 3, tzinfo=SHANGHAI).timestamp() * 1000),
        "announcementTitle": "关于回购公司股份方案的公告",
        "adjunctUrl": "plan.pdf",
        "secCode": "600880",
    }
    monkeypatch.setattr(
        collector,
        "request",
        lambda *_: {"stockList": [{"code": "600880", "zwjc": "测试公司", "orgId": "org"}]},
    )
    monkeypatch.setattr(collector, "notices", lambda *_: [notice])
    monkeypatch.setattr(collector, "calendar", lambda *_: days)
    monkeypatch.setattr(
        "jevstock.collection.fetch_announcement",
        lambda url, metadata, *_: Announcement(**metadata, source_url=url, text="仅用于适配器测试的方案正文"),
    )

    def conflict(*_):
        raise ValueError("two source close conflict")

    monkeypatch.setattr(collector, "quotes", conflict)
    try:
        snapshot = collector.collect(
            CollectionRequest(
                symbols=["600880"], start=days[2], end=days[-1], lookback_days=10, warmup_sessions=2
            ),
            lambda *_: None,
        )
    finally:
        collector.close()
    summary = dataset_summary(snapshot)
    assert snapshot.announcements and not snapshot.bars
    assert summary["research_available"] and not summary["market_available"]
    assert "two source close conflict" in summary["warnings"][0]
    record = json.loads((tmp_path / "runtime/collections" / f"{snapshot.digest}.json").read_text())
    assert record["data_issues"] == snapshot.data_issues
