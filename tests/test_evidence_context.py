from datetime import date

import pytest

from jevstock.data import Announcement, Company, Snapshot
from jevstock.repurchase_replay import replay_announcements

DAYS = [date(2024, 9, day) for day in (9, 10, 11, 12, 13)]
OLD_REF = "《回购公司股份的回购报告书》（公告编号：临2024-021）"
CURRENT_REF = "《回购公司股份的回购报告书》（公告编号：临2024-059）"


def replay(text):
    def document(doc_id, role, day, title, body):
        return Announcement(
            id=doc_id,
            symbol="603259",
            role=role,
            precision="day",
            published_at=day.isoformat(),
            title=title,
            text=body,
            source_url=f"https://example.test/{doc_id}.pdf",
        )

    docs = [
        document("old", "plan", DAYS[0], "前次回购方案", "公告编号：临2024-021"),
        document("current", "plan", DAYS[2], "本次回购方案", "公告编号：临2024-059"),
        document("update", "update", DAYS[3], "回购实施结果", text),
    ]
    snapshot = Snapshot(
        id="context-test",
        kind="source",
        description="回购语境回归测试",
        source_note="pytest",
        calendar=DAYS,
        companies=[Company(symbol="603259", name="样本")],
        bars=[],
        announcements=docs,
    )
    return replay_announcements(snapshot, DAYS[-1], ["603259"])


@pytest.mark.parametrize("qualifier", ["此处仅作历史方案对照", "该报告与本次回购无关"])
def test_postposed_qualifier_keeps_both_plans_for_review(qualifier):
    result = replay(f"具体内容详见{OLD_REF}，{qualifier}。本次回购按9月11日披露的新方案执行。")
    assert not result.assigned
    assert {pair.plan_id for pair in result.pairs if pair.evidence_kept} == {"old", "current"}


def test_current_citation_and_status_survive_a_separate_historical_sentence():
    result = replay(
        f"详见{OLD_REF}，仅供参考。具体内容详见{CURRENT_REF}。此前公司完成回购股份。公司已完成回购股份。"
    )
    assert result.assigned == {("current", "update")}
    evidence = result.updates["update"]
    assert (evidence.status, evidence.status_quote) == ("已完成", "公司已完成回购股份")


@pytest.mark.parametrize(
    "status",
    [
        "此前公司完成回购股份。",
        "此前公司完成回购股份。本次回购尚未完成。",
        "公司完成回购股份。经核对，公司尚未完成本次回购。",
    ],
)
def test_historical_or_contradicted_status_cannot_confirm_completion(status):
    result = replay(f"本轮方案详见{CURRENT_REF}。{status}")
    assert result.assigned == {("current", "update")}
    evidence = result.updates["update"]
    assert evidence.status == "待核验" and not evidence.status_quote and evidence.review_reason
