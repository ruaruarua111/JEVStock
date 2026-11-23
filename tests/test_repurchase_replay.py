from dataclasses import replace
from datetime import date
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from jevstock.cases import CASES
from jevstock.config import ROOT, Settings
from jevstock.data import Announcement, Company, Snapshot
from jevstock.decision_audit import audit_decisions
from jevstock.repurchase_evidence import inspect_announcements
from jevstock.repurchase_replay import replay_announcements, screening_counts

DAYS = [date(2024, 9, day) for day in (9, 10, 11, 12, 13, 26, 27, 30)]
PLAN_REF = "《关于回购公司股份的回购报告书》（公告编号：临 2024-059）"


def doc(id, role, published, title, text):
    return Announcement(
        id=id,
        symbol="603259",
        role=role,
        published_at=f"2024-09-{published:02}",
        precision="day",
        title=title,
        text=text,
        source_url=f"https://example.test/{id}.pdf",
    )


@pytest.fixture
def source_snapshot():
    return Snapshot(
        id="replay-test",
        kind="source",
        description="构造的回放测试文本",
        source_note="pytest test data",
        calendar=DAYS,
        companies=[Company(symbol="603259", name="样本公司")],
        bars=[],
        announcements=[
            doc("previous", "plan", 9, "上一次回购方案", "证券代码：603259 公告编号：临 2024-021"),
            doc("current", "plan", 11, "本轮回购方案", "证券代码：603259 公告编号：临 2024-059"),
            doc(
                "progress",
                "update",
                12,
                "首次回购进展",
                "公司继前次于9月完成股份回购后。"
                f"具体内容详见{PLAN_REF}。公司首次实施回购股份，回购股份数为500股。",
            ),
            doc("result", "update", 28, "回购实施结果", f"方案详见{PLAN_REF}。公司完成第三次回购股份。"),
        ],
    )


def test_replay_uses_raw_references_and_historical_visibility(source_snapshot):
    before = replay_announcements(source_snapshot, DAYS[-2], ["603259"])
    assert before.assigned == {("current", "progress")}
    assert "result" not in before.updates
    assert before.updates["progress"].status == "进行中"
    assert before.updates["progress"].background == ("继前次于9月完成股份回购后",)
    assert before.updates["progress"].plan_citations[0].quote == PLAN_REF.replace(" ", "")

    after = replay_announcements(source_snapshot, DAYS[-1], ["603259"])
    assert after.assigned == {("current", "progress"), ("current", "result")}
    assert after.updates["result"].status == "已完成"
    counts = screening_counts(after, after.assigned)
    assert [count["保留候选"] for count in counts] == [4, 4, 2]
    assert [count["漏筛真配对"] for count in counts] == [0, 0, 0]


def decision_labels(snapshot, as_of, expected):
    visible = snapshot.visible_documents(as_of, ["603259"])
    return {
        "snapshot_sha256": snapshot.digest,
        "as_of": as_of.isoformat(),
        "labels": [
            {
                "plan_id": plan.id,
                "update_id": update.id,
                "truth": expected[update.id] == plan.id,
                "reason": "测试用的参考配对",
            }
            for plan in visible
            if plan.role == "plan"
            for update in visible
            if update.role == "update"
        ],
    }


def test_decision_audit_uses_the_explicit_plan_date_for_an_older_round(source_snapshot):
    result = doc("result", "update", 28, "回购实施结果", "回购方案首次披露日 2024/9/9，由董事会提议")
    snapshot = source_snapshot.model_copy(
        update={"announcements": [*source_snapshot.announcements[:-1], result]}
    )
    labels = decision_labels(snapshot, DAYS[-1], {"progress": "current", "result": "previous"})
    audit = audit_decisions(snapshot, DAYS[-1], labels)

    row = next(row for row in audit["updates"] if row["update_id"] == "result")
    assert row["decisions"]["latest_plan"]["outcome"] == "wrong"
    assert row["decisions"]["plan_number"]["outcome"] == "needs_review"
    assert row["decisions"]["number_or_date"] == {
        "plan_id": "previous",
        "basis": "first_disclosure_date",
        "evidence": "回购方案首次披露日2024/9/9",
        "outcome": "correct",
    }
    assert audit["summary"]["number_or_date"] == {
        "correct": 2,
        "wrong": 0,
        "needs_review": 0,
        "coverage": 1.0,
        "accuracy_when_decided": 1.0,
    }
    earlier = audit_decisions(
        snapshot, DAYS[-2], decision_labels(snapshot, DAYS[-2], {"progress": "current"})
    )
    assert [row["update_id"] for row in earlier["updates"]] == ["progress"]


@pytest.mark.parametrize(
    ("text", "extra_plan_day", "reason"),
    [
        ("历次回购方案首次披露日 2024/9/9", None, "no_structured_disclosure_date"),
        (
            "回购方案首次披露日 2024/9/9\n回购方案首次披露日 2024/9/11",
            None,
            "conflicting_disclosure_dates",
        ),
        (
            "详见《本次回购报告书》（临2024-075）。\n回购方案首次披露日 2024/9/9",
            None,
            "reference_needs_review",
        ),
        ("回购方案首次披露日 2024/9/29", 29, "no_eligible_plan_on_disclosure_day"),
        ("回购方案首次披露日 2024/9/9", 9, "disclosure_day_needs_review"),
        ("回购方案首次披露日 2024/9/99", None, "invalid_disclosure_date"),
        ("回购方案首次披露日 2024/9/9至2024/9/11", None, "invalid_disclosure_date"),
    ],
)
def test_ambiguous_or_unavailable_date_keeps_the_decision_pending(
    source_snapshot, text, extra_plan_day, reason
):
    result = doc("result", "update", 28, "回购实施结果", text)
    filings = [*source_snapshot.announcements[:-1], result]
    if extra_plan_day is not None:
        filings.append(doc("extra", "plan", extra_plan_day, "另一回购方案", "公司披露回购计划。"))
    snapshot = source_snapshot.model_copy(update={"announcements": filings})
    labels = decision_labels(snapshot, DAYS[-1], {"progress": "current", "result": "previous"})
    report = audit_decisions(snapshot, DAYS[-1], labels)
    result_row = next(row for row in report["updates"] if row["update_id"] == "result")
    decision = result_row["decisions"]["number_or_date"]
    assert (decision["plan_id"], decision["basis"], decision["outcome"]) == (None, reason, "needs_review")
    if extra_plan_day == 29:
        assert "extra" not in result_row["eligible_plan_ids"]


@pytest.mark.parametrize(
    "text",
    [
        "共完成500股，另有未编号的原方案。",
        f"详见{PLAN_REF}。另详见《本次回购报告书》（临2024-021）。",
        f"详见{PLAN_REF}。另披露《本次回购报告书（修订稿）》（临2024-075）。",
        f"回购方案首次披露日2024/9/10。详见{PLAN_REF}。",
        f"前次实施事项参照此前发布的{PLAN_REF}。",
    ],
)
def test_ambiguous_source_references_leave_candidates_in_scope(source_snapshot, text):
    plans = [doc for doc in source_snapshot.announcements if doc.role == "plan"]
    update = doc("ambiguous", "update", 12, "回购进展", text)
    _, results = inspect_announcements([*plans, update], DAYS)
    assert results[update.id].plan_id is None
    assert results[update.id].review_reason
    snapshot = source_snapshot.model_copy(update={"announcements": [*plans, update]})
    replay = replay_announcements(snapshot, DAYS[-1], ["603259"])
    assert len(replay.pairs) == 2 and all(pair.evidence_kept for pair in replay.pairs)


def test_replay_view_recomputes_when_the_date_changes(source_snapshot, monkeypatch):
    import jevstock.replay_page as page

    manifest = SimpleNamespace(cutoffs=DAYS[-2:], references=[])
    monkeypatch.setattr(page, "load_study", lambda *_: (manifest, source_snapshot))
    monkeypatch.setitem(CASES, "wuxi-third", replace(CASES["wuxi-third"], plan_id="current"))
    monkeypatch.setattr("jevstock.config.settings", lambda: Settings(root=ROOT))
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
    app.query_params["view"] = "replay"
    app.run()
    assert not app.exception and not app.error
    assert app.title[0].value == "案例演示"
    assert app.dataframe[0].value.iloc[-1]["状态"] == "进行中"
    assert all("回购实施结果" not in labels for labels in app.selectbox[-1].options)
    assert not any("观察日对比" in element.value for element in app.markdown)
    app.selectbox[1].set_value(DAYS[-1].isoformat()).run()
    assert not app.exception and not app.error
    assert app.dataframe[0].value.iloc[-1]["状态"] == "已完成"
    assert "回购实施结果" in app.selectbox[-1].options
    assert any("09 月 27 日 进行中 → 09 月 30 日 已完成" in element.value for element in app.markdown)


def test_matched_filing_with_unknown_status_is_visible_in_both_tabs(source_snapshot, monkeypatch):
    import jevstock.replay_page as page

    update = doc("result", "update", 28, "回购实施结果", f"方案详见{PLAN_REF}。本次股份变动正在核对。")
    snapshot = source_snapshot.model_copy(
        update={"announcements": [*source_snapshot.announcements[:-1], update]}
    )
    manifest = SimpleNamespace(cutoffs=DAYS[-2:], references=[])
    monkeypatch.setattr(page, "load_study", lambda *_: (manifest, snapshot))
    monkeypatch.setitem(CASES, "wuxi-third", replace(CASES["wuxi-third"], plan_id="current"))
    monkeypatch.setattr("jevstock.config.settings", lambda: Settings(root=ROOT))
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
    app.query_params["view"] = "replay"
    app.query_params["on"] = DAYS[-1].isoformat()
    app.run()

    assert not app.exception and not app.error
    assert app.dataframe[0].value.iloc[-1]["状态"] == "待核验"
    assert [
        selector.value
        for selector in app.selectbox
        if selector.label in {"查看哪份公告的原文依据", "选择待核验公告"}
    ] == ["result", "result"]
