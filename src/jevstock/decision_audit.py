"""Compare reproducible plan-assignment rules over visible, labelled filings."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date

from .data import Announcement, Snapshot
from .experiments import validate_labels
from .repurchase_evidence import FIRST_DISCLOSURE, REVISION, UpdateEvidence
from .repurchase_replay import PAIR_SQL, replay_announcements

METHODS = ("latest_plan", "plan_number", "number_or_date")


@dataclass(frozen=True)
class PlanDecision:
    plan_id: str | None
    basis: str
    evidence: str = ""


def _latest_plan(candidates: list[Announcement]) -> PlanDecision:
    latest = max((plan.disclosure_day() for plan in candidates), default=None)
    if latest is None:
        return PlanDecision(None, "no_eligible_plan")
    on_latest = [plan for plan in candidates if plan.disclosure_day() == latest]
    if len(on_latest) != 1:
        return PlanDecision(None, "multiple_plans_on_latest_day")
    return PlanDecision(on_latest[0].id, "latest_disclosure_day")


def _by_disclosure_date(
    update: Announcement, evidence: UpdateEvidence, candidates: list[Announcement]
) -> PlanDecision:
    # 正文引用未解开或涉及修订时继续待核验，日期线索不能覆盖已有冲突。
    if evidence.plan_citations or REVISION.search(update.title):
        return PlanDecision(None, "reference_needs_review", evidence.review_reason)
    field = next(
        (
            match
            for line in update.text.splitlines()
            if (match := FIRST_DISCLOSURE.match("".join(line.split()))) is not None
        ),
        None,
    )
    if field is None:
        return PlanDecision(None, "no_structured_disclosure_date")
    quote = field[0]
    if field.string[field.end() : field.end() + 1] not in ("", "，", ",", "。", "；", ";"):
        return PlanDecision(None, "invalid_disclosure_date", quote)
    try:
        day = date(*map(int, field.groups()))
        dates = {
            date(*map(int, parts)) for parts in FIRST_DISCLOSURE.findall(" ".join(evidence.first_disclosure))
        }
    except ValueError:
        return PlanDecision(None, "invalid_disclosure_date", quote)
    if dates != {day}:
        return PlanDecision(None, "conflicting_disclosure_dates", quote)
    on_day = [plan for plan in candidates if plan.disclosure_day() == day]
    if not on_day:
        return PlanDecision(None, "no_eligible_plan_on_disclosure_day", quote)
    if len(on_day) != 1 or REVISION.search(on_day[0].title):
        return PlanDecision(None, "disclosure_day_needs_review", quote)
    return PlanDecision(on_day[0].id, "first_disclosure_date", quote)


def audit_decisions(snapshot: Snapshot, as_of: date, labels: dict) -> dict:
    symbols = [company.symbol for company in snapshot.companies]
    validate_labels(labels, snapshot, as_of, symbols=symbols)
    replay = replay_announcements(snapshot, as_of, symbols)
    docs = {doc.id: doc for doc in replay.visible}
    eligible = defaultdict(list)
    for pair in replay.pairs:
        if pair.same_company and pair.time_pass:
            eligible[pair.update_id].append(docs[pair.plan_id])
    assigned = {update_id: plan_id for plan_id, update_id in replay.assigned}

    predictions = {}
    for update_id, evidence in replay.updates.items():
        candidates = eligible[update_id]
        plan_id = assigned.get(update_id)
        number = (
            PlanDecision(plan_id, "plan_number", evidence.plan_citations[0].quote)
            if plan_id is not None
            else PlanDecision(None, "no_verified_number", evidence.review_reason)
        )
        predictions[update_id] = {
            "latest_plan": _latest_plan(candidates),
            "plan_number": number,
            "number_or_date": number
            if plan_id is not None
            else _by_disclosure_date(docs[update_id], evidence, candidates),
        }

    # 一份更新只评一个归属决策。参考配对到这里才参与，避免把标注当成证据。
    positive_rows = [row for row in labels["labels"] if row["truth"]]
    gold = {row["update_id"]: row["plan_id"] for row in positive_rows}
    if gold.keys() != predictions.keys() or len(gold) != len(positive_rows):
        raise ValueError("归属评测需要为每份可见更新公告提供唯一的参考方案")
    counts = {method: {"correct": 0, "wrong": 0, "needs_review": 0} for method in METHODS}
    updates = []
    for update_id, decisions in predictions.items():
        expected = gold[update_id]
        results = {}
        for method, decision in decisions.items():
            if decision.plan_id is None:
                outcome = "needs_review"
            else:
                outcome = "correct" if decision.plan_id == expected else "wrong"
            counts[method][outcome] += 1
            results[method] = asdict(decision) | {"outcome": outcome}
        updates.append(
            {
                "update_id": update_id,
                "title": docs[update_id].title,
                "source_url": docs[update_id].source_url,
                "expected_plan_id": expected,
                "eligible_plan_ids": [plan.id for plan in eligible[update_id]],
                "decisions": results,
            }
        )
    for score in counts.values():
        decided = score["correct"] + score["wrong"]
        score["coverage"] = decided / len(updates) if updates else None
        score["accuracy_when_decided"] = score["correct"] / decided if decided else None
    return {
        "snapshot": snapshot.id,
        "snapshot_sha256": snapshot.digest,
        "as_of": as_of.isoformat(),
        "symbols": symbols,
        "labelled_updates": len(updates),
        "screening_sql": PAIR_SQL,
        "summary": counts,
        "updates": updates,
    }
