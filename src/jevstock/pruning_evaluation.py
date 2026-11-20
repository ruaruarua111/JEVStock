"""Audit the two JEVDB predicates used before model judgement."""

from __future__ import annotations

from contextlib import closing
from datetime import date
from time import perf_counter

from .data import Snapshot
from .experiments import validate_labels
from .research import COMPANY_KEY_OVERLAP, PLAN_KEY_OVERLAP, compile_task, open_jevdb

# 保留每一对候选及两条筛选条件的结果，矩阵才能标出候选在哪一步被排除。
SCREENING_SQL = f"""
WITH plans AS (SELECT * FROM audit_documents WHERE role='plan'),
     updates AS (SELECT * FROM audit_documents WHERE role='update')
SELECT p.id, u.id, {COMPANY_KEY_OVERLAP} AS same_company,
       {PLAN_KEY_OVERLAP} AS compatible_plan_key
FROM plans p CROSS JOIN updates u
ORDER BY p.id, u.id
""".strip()


def audit_pruning(
    snapshot: Snapshot, as_of: date, labels: dict, *, max_document_chars: int | None = None
) -> dict:
    symbols = [company.symbol for company in snapshot.companies]
    compile_task("检查回购方案与公告更新的配对", symbols, as_of, snapshot)
    validate_labels(labels, snapshot, as_of, symbols=symbols)
    visible = [
        doc
        for doc in snapshot.visible_documents(as_of, symbols)
        if doc.extraction == "complete" and doc.text.strip()
    ]
    if max_document_chars is not None and any(len(doc.text.strip()) > max_document_chars for doc in visible):
        raise ValueError("部分标注公告超出当前研究正文预算")
    with closing(open_jevdb()) as con:
        con.execute("SET threads=1")
        con.execute(
            """
            CREATE TEMP TABLE audit_documents(
              id VARCHAR, role VARCHAR, company_keys VARCHAR[], plan_keys VARCHAR[]
            )
            """
        )
        if visible:
            con.executemany(
                "INSERT INTO audit_documents VALUES (?, ?, ?, ?)",
                [(doc.id, doc.role, [doc.symbol], doc.plan_keys) for doc in visible],
            )
        started = perf_counter()
        decisions = con.execute(SCREENING_SQL).fetchall()
        elapsed_ms = (perf_counter() - started) * 1000

    # 筛选完成后再接人工标签，统计正确配对有没有被误删。
    references = {(row["plan_id"], row["update_id"]): row for row in labels["labels"]}
    rows = []
    for plan_id, update_id, same_company, compatible_key in decisions:
        retained = bool(same_company and compatible_key)
        removed_by = None
        if not same_company:
            removed_by = "company"
        elif not compatible_key:
            removed_by = "plan_key"
        rows.append(
            references[(plan_id, update_id)]
            | {
                "company_pass": bool(same_company),
                "plan_key_pass": bool(compatible_key),
                "retained": retained,
                "removed_by": removed_by,
            }
        )
    return {
        "snapshot_sha256": snapshot.digest,
        "as_of": as_of.isoformat(),
        "symbols": symbols,
        "method": "jevdb_keys_only",
        "sql": SCREENING_SQL,
        "sql_elapsed_ms": round(elapsed_ms, 3),
        "counts": {
            "initial": len(rows),
            "after_company": sum(row["company_pass"] for row in rows),
            "after_plan_key": sum(row["retained"] for row in rows),
            "labelled_positive": sum(row["truth"] for row in rows),
            "positive_removed": sum(row["truth"] and not row["retained"] for row in rows),
            "negative_retained": sum(not row["truth"] and row["retained"] for row in rows),
        },
        "documents": [
            {
                "id": doc.id,
                "symbol": doc.symbol,
                "role": doc.role,
                "title": doc.title,
                "published_at": doc.published_at,
                "available_at": doc.available_at(snapshot.calendar).isoformat(),
                "source_url": doc.source_url,
                "sha256": doc.sha256,
                "plan_keys": doc.plan_keys,
                "key_evidence": doc.key_evidence,
            }
            for doc in visible
        ],
        "pairs": rows,
    }
