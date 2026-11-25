"""Replay only the source evidence visible at the selected market close."""

from __future__ import annotations

from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import date

from .data import Announcement, Snapshot
from .experiments import metrics, validate_labels
from .repurchase_evidence import Citation, UpdateEvidence, inspect_announcements
from .research import (
    COMPANY_KEY_OVERLAP,
    PLAN_CANDIDATE_OVERLAP,
    PLAN_KEY_OVERLAP,
    PLAN_PRECEDES_UPDATE,
    open_jevdb,
)

PAIR_SQL = f"""
WITH plans AS (SELECT * FROM replay_documents WHERE role = 'plan'),
     updates AS (SELECT * FROM replay_documents WHERE role = 'update')
SELECT p.id, u.id, {COMPANY_KEY_OVERLAP} AS same_company,
       {PLAN_KEY_OVERLAP} AS reviewed_key_pass,
       {PLAN_PRECEDES_UPDATE} AS time_pass,
       {PLAN_CANDIDATE_OVERLAP} AS reference_pass
FROM plans p CROSS JOIN updates u
ORDER BY p.available_at, u.available_at, p.id, u.id
""".strip()


@dataclass(frozen=True)
class PairCheck:
    plan_id: str
    update_id: str
    same_company: bool
    reviewed_key_pass: bool
    time_pass: bool
    reference_pass: bool

    @property
    def v12_kept(self) -> bool:
        return self.same_company and self.reviewed_key_pass

    @property
    def evidence_kept(self) -> bool:
        return self.same_company and self.time_pass and self.reference_pass


@dataclass(frozen=True)
class Replay:
    visible: list[Announcement]
    plan_headers: dict[str, Citation | None]
    updates: dict[str, UpdateEvidence]
    pairs: list[PairCheck]
    incomplete: list[Announcement]

    @property
    def assigned(self) -> set[tuple[str, str]]:
        # 这里只确认方案归属，事件状态从 updates 单独读取。
        return {
            (pair.plan_id, pair.update_id)
            for pair in self.pairs
            if pair.evidence_kept and self.updates[pair.update_id].plan_id == pair.plan_id
        }


def replay_announcements(snapshot: Snapshot, as_of: date, symbols: list[str]) -> Replay:
    if snapshot.kind != "source" or as_of not in snapshot.calendar:
        raise ValueError("回放需要真实公告快照和快照内的交易日")
    visible = snapshot.visible_documents(as_of, symbols)
    usable, incomplete = [], []
    for doc in visible:
        target = usable if doc.extraction == "complete" and doc.text.strip() else incomplete
        target.append(doc)
    headers, evidence = inspect_announcements(usable, snapshot.visibility_calendar)
    with closing(open_jevdb()) as con:
        con.execute("SET threads = 1")
        con.execute("""
            CREATE TEMP TABLE replay_documents(
              id VARCHAR, role VARCHAR, disclosed_on DATE, available_at TIMESTAMPTZ,
              company_keys VARCHAR[], plan_keys VARCHAR[], candidate_plan_ids VARCHAR[]
            )
        """)
        rows = []
        # 正文归属未确定时把候选键留空，保留同公司且可见顺序合适的方案。
        for doc in usable:
            plan_id = doc.id if doc.role == "plan" else evidence[doc.id].plan_id
            rows.append(
                (
                    doc.id,
                    doc.role,
                    doc.disclosure_day(),
                    doc.available_at(snapshot.visibility_calendar),
                    [doc.symbol],
                    doc.plan_keys,
                    [plan_id] if plan_id else None,
                )
            )
        if rows:
            con.executemany("INSERT INTO replay_documents VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
        pairs = [PairCheck(*row) for row in con.execute(PAIR_SQL).fetchall()]
    return Replay(visible, headers, evidence, pairs, incomplete)


def screening_sets(replay: Replay) -> dict[str, set[tuple[str, str]]]:
    return {
        "all": {(pair.plan_id, pair.update_id) for pair in replay.pairs},
        "registered_keys": {(pair.plan_id, pair.update_id) for pair in replay.pairs if pair.v12_kept},
        "source_evidence": {(pair.plan_id, pair.update_id) for pair in replay.pairs if pair.evidence_kept},
    }


def screening_counts(replay: Replay, positives: set[tuple[str, str]]) -> list[dict]:
    """Use reference answers only after the source rules and SQL have finished."""
    labels = {
        "all": "全量候选",
        "registered_keys": "V1.2 已登记编号",
        "source_evidence": "正文引用 + 可见顺序",
    }
    return [
        {
            "方法": labels[method],
            "保留候选": len(pairs),
            "漏筛真配对": len(positives - pairs),
        }
        for method, pairs in screening_sets(replay).items()
    ]


def audit_source_replay(snapshot: Snapshot, as_of: date, labels: dict) -> dict:
    symbols = [company.symbol for company in snapshot.companies]
    validate_labels(labels, snapshot, as_of, symbols=symbols)
    replay = replay_announcements(snapshot, as_of, symbols)
    positives = {(row["plan_id"], row["update_id"]) for row in labels["labels"] if row["truth"]}
    references = {(row["plan_id"], row["update_id"]): row for row in labels["labels"]}
    return {
        "snapshot": snapshot.id,
        "sha256": snapshot.digest,
        "as_of": as_of.isoformat(),
        "screening": screening_counts(replay, positives),
        "automatic_assignment": metrics(replay.assigned, positives),
        "updates": {doc_id: asdict(evidence) for doc_id, evidence in replay.updates.items()},
        # 原文规则已执行完毕才附上参考答案，不能让评测标签参与筛选。
        "pairs": [
            asdict(pair) | {"retained": pair.evidence_kept} | references[(pair.plan_id, pair.update_id)]
            for pair in replay.pairs
        ],
        "documents": [
            {"id": doc.id, "title": doc.title, "symbol": doc.symbol, "role": doc.role}
            for doc in replay.visible
        ],
    }
