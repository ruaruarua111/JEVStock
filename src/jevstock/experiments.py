from __future__ import annotations

import json
import random
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path

from .config import MODEL_REVISION, Settings
from .data import SHANGHAI, Snapshot
from .research import (
    MATCH_CONDITION,
    PLAN_PRECEDES_UPDATE,
    ResearchEngine,
    compile_task,
    native_connection,
    sql_string,
)


def metrics(actual: set, expected: set) -> dict:
    tp, fp, fn = len(actual & expected), len(actual - expected), len(expected - actual)
    precision = tp / (tp + fp) if tp + fp else (1.0 if not expected else 0.0)
    recall = tp / (tp + fn) if tp + fn else 1.0
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": precision,
        "recall": recall,
        "f1": 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
    }


def load_labels(path: Path, snapshot: Snapshot, as_of: date, *, symbols: list[str] | None = None) -> dict:
    labels = json.loads(path.read_text(encoding="utf-8"))
    return validate_labels(labels, snapshot, as_of, symbols=symbols)


def validate_labels(
    labels: dict, snapshot: Snapshot, as_of: date, *, symbols: list[str] | None = None
) -> dict:
    # 标签须覆盖本次可见的全部候选，包括本该被筛掉的组合。
    if labels["snapshot_sha256"] != snapshot.digest or labels["as_of"] != as_of.isoformat():
        raise ValueError("标注必须绑定同一数据快照与截止日")
    watchlist = [c.symbol for c in snapshot.companies] if symbols is None else symbols
    docs = [
        d
        for d in snapshot.visible_documents(as_of, watchlist)
        if d.extraction == "complete" and d.text.strip()
    ]
    universe = {(p.id, u.id) for p in docs if p.role == "plan" for u in docs if u.role == "update"}
    rows = labels["labels"]
    if (
        len(rows) != len(universe)
        or {(r["plan_id"], r["update_id"]) for r in rows} != universe
        or any(type(r["truth"]) is not bool or not r.get("reason") for r in rows)
    ):
        raise ValueError("标注必须逐一覆盖完整候选集合、含布尔真值及原文依据")
    return labels


def benchmark(
    snapshot: Snapshot,
    config: Settings,
    as_of: date,
    repeats: int = 2,
    labels_path: Path | None = None,
    progress=None,
    *,
    symbols: list[str] | None = None,
) -> dict:
    if not 1 <= repeats <= 10:
        raise ValueError("repeats 必须为 1..10")
    watchlist = [c.symbol for c in snapshot.companies] if symbols is None else symbols
    task = compile_task("整理回购计划与进展的对应证据", watchlist, as_of, snapshot)
    labels = load_labels(labels_path, snapshot, as_of, symbols=task.symbols) if labels_path else None
    expected = {(r["plan_id"], r["update_id"]) for r in labels["labels"] if r["truth"]} if labels else None
    label_count = len(labels["labels"]) if labels else 0
    results = []
    generator = random.Random(42)
    for repeat in range(repeats):
        modes = ["slow", "fast", "cascade", "full"]
        generator.shuffle(modes)
        for mode in modes:
            # 四组沿用同一份任务，把状态分类和证据评分等展示查询留给研究页。
            report = ResearchEngine(config).run(snapshot, task, mode, enrich=False)
            join = report["queries"][0] if report["queries"] else {}
            native = next(iter(join.get("stats", [])), {})
            actual = sorted((e["plan_id"], e["update_id"]) for e in report["events"])
            raw = {(r["plan_id"], r["update_id"]) for r in join.get("result_rows", [])}
            calls = report.get("model_calls", [])
            audited = report.get("model_audit_available", False)
            quality = None
            if expected is not None and label_count and report["status"] != "failed":
                quality = metrics(raw, expected)
                quality["tn"] = label_count - quality["tp"] - quality["fp"] - quality["fn"]
                quality["accuracy"] = (quality["tp"] + quality["tn"]) / label_count
            results.append(
                {
                    "mode": mode,
                    "repeat": repeat,
                    "run_id": report["id"],
                    "status": report["status"],
                    "error": report.get("error"),
                    "pending": report["pending"],
                    "pairs_returned": actual,
                    "elapsed_ms": report["elapsed_ms"],
                    "native": native,
                    "raw_pairs_returned": sorted(raw),
                    "quality": quality,
                    "quality_after_invariant_checks": metrics(set(actual), expected) if quality else None,
                    "fast_http_calls": sum(c["stage"] == "fast" for c in calls) if audited else None,
                    "slow_http_calls": sum(c["stage"] == "slow" for c in calls) if audited else None,
                    "slow_decisions": sum(c.get("items", 0) for c in calls if c["stage"] == "slow")
                    if audited
                    else None,
                    "model_calls": calls,
                }
            )
            if progress:
                progress(results[-1])
    references = {
        row["repeat"]: row["pairs_returned"]
        for row in results
        if row["mode"] == "slow" and row["status"] == "completed"
    }
    cascade_runs = {row["repeat"]: row for row in results if row["mode"] == "cascade"}
    pruning_comparisons = []
    for row in results:
        baseline = references.get(row["repeat"])
        row["agrees_with_slow"] = (
            row["pairs_returned"] == baseline if baseline is not None and row["status"] != "failed" else None
        )
        if row["mode"] == "full":
            cascade = cascade_runs[row["repeat"]]
            only_cascade, only_pruned = None, None
            # 两组都跑完才比较公告 ID。配对数相同也可能匹配到不同的公告。
            if cascade["status"] == row["status"] == "completed":
                cascade_matches = set(cascade["pairs_returned"])
                pruned_matches = set(row["pairs_returned"])
                only_cascade = sorted(cascade_matches - pruned_matches)
                only_pruned = sorted(pruned_matches - cascade_matches)
            pruning_comparisons.append(
                {
                    "repeat": row["repeat"],
                    "cascade_input_pairs": cascade["native"].get("pairs"),
                    "pruned_input_pairs": row["native"].get("pairs"),
                    "only_cascade": only_cascade,
                    "only_pruned": only_pruned,
                }
            )
    result = {
        "workload": "only the identical repurchase semantic JOIN; display enrichment excluded in ALL modes",
        "created_at": datetime.now(SHANGHAI).isoformat(timespec="seconds"),
        "snapshot": snapshot.digest,
        "profile": config.profile,
        "as_of": as_of.isoformat(),
        "symbols": task.symbols,
        "cache_note": "new DuckDB connection each trial; JEVDB cache is query-local; no application result cache",
        "temperature_note": "service model load not included; first run is not claimed to be cold; compare warm repeats separately",
        "quality_note": "agreement with slow model is not ground-truth accuracy; fixture scorer is not an AI quality benchmark",
        "labels": labels,
        "labels_sha256": sha256(labels_path.read_bytes()).hexdigest() if labels_path else None,
        "results": results,
        "pruning_comparisons": pruning_comparisons,
    }
    folder = config.runtime / "experiments"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"benchmark-{report['id']}.json"
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(target)
    return result


def latest_benchmark(
    folder: Path, *, snapshot: str, profile: str, as_of: str, symbols: list[str], labels: dict | None = None
) -> dict | None:
    """Find a saved comparison with all four scope fields and per-round summaries."""
    scope = {"snapshot": snapshot, "profile": profile, "as_of": as_of, "symbols": symbols}
    paths = sorted(folder.glob("benchmark-*.json"), key=lambda path: path.stat().st_mtime, reverse=True)
    for path in paths:
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (
            isinstance(report, dict)
            and all(report.get(field) == value for field, value in scope.items())
            and (labels is None or report.get("labels") == labels)
            and all(
                isinstance(report.get(field), list) and report[field]
                for field in ("results", "pruning_comparisons")
            )
        ):
            return report
    return None


def calibrate(observations: list[dict], max_error: float = 0.05) -> dict:
    """Fit on calibration groups, measure on disjoint test groups. Never fit on test."""
    if not 0 <= max_error <= 0.2:
        raise ValueError("max_error 超出允许范围")
    original_count = len(observations)
    unique, unkeyed = {}, []
    for row in observations:
        identity = row.get("decision_sha256")
        if not identity:
            unkeyed.append(row)
            continue
        if identity in unique:
            old = unique[identity]
            if old["truth"] != row["truth"] or old["split"] != row["split"]:
                raise ValueError("相同语义输入存在真值冲突或跨集合重复")
        else:
            unique[identity] = row
    observations = [*unique.values(), *unkeyed]
    groups: dict[str, set[str]] = {}
    revisions = {row.get("model_revision") for row in observations if row.get("model_revision")}
    conditions = {row.get("condition") for row in observations if row.get("condition")}
    if (revisions and revisions != {MODEL_REVISION}) or len(conditions) > 1:
        raise ValueError("不同模型版本或谓词的概率不能共用校准阈值")
    for row in observations:
        if row["split"] not in {"calibration", "test"} or type(row["truth"]) is not bool:
            raise ValueError("每条观测需要明确 split 和人工 Boolean truth")
        if not 0 <= row["probability"] <= 1 or not row.get("evidence"):
            raise ValueError("概率或标注证据无效")
        groups.setdefault(row["plan_group"], set()).add(row["split"])
    if any(len(splits) != 1 for splits in groups.values()):
        raise ValueError("同一回购计划泄漏到校准集和测试集")
    train = [o for o in observations if o["split"] == "calibration"]
    test = [o for o in observations if o["split"] == "test"]
    if not train or not test:
        raise ValueError("必须提供按计划分组的校准集和独立测试集")

    def errors(rows, low, high):
        positives = sum(r["truth"] for r in rows)
        negatives = len(rows) - positives
        rejected = sum(r["truth"] and r["probability"] < low for r in rows)
        accepted = sum(not r["truth"] and r["probability"] >= high for r in rows)
        return {
            "false_reject_rate": rejected / positives if positives else None,
            "false_accept_rate": accepted / negatives if negatives else None,
            "escalation_rate": sum(low <= r["probability"] < high for r in rows) / len(rows),
            "positives": positives,
            "negatives": negatives,
        }

    bounds = sorted({0.0, 1.000001, *(row["probability"] for row in train)})
    low, high, best = 0.0, 1.000001, -1
    for lo in bounds:
        for hi in bounds:
            if lo > hi:
                continue
            e = errors(train, lo, hi)
            if e["false_reject_rate"] is None or e["false_accept_rate"] is None:
                continue
            accepted = 1 - e["escalation_rate"]
            if (
                e["false_reject_rate"] <= max_error
                and e["false_accept_rate"] <= max_error
                and accepted > best
            ):
                low, high, best = lo, hi, accepted
    training, holdout = errors(train, low, high), errors(test, low, high)
    eligible = all(
        row.get("dataset_kind") == "source" and row.get("decision_sha256") for row in observations
    ) and all(
        e["positives"] >= 20
        and e["negatives"] >= 20
        and e["false_reject_rate"] <= max_error
        and e["false_accept_rate"] <= max_error
        for e in (training, holdout)
    )
    return {
        "model_revision": MODEL_REVISION,
        "low": low,
        "high": high,
        "eligible_for_review": eligible,
        "unique_decisions": len(observations),
        "ignored_duplicates": original_count - len(observations),
        "calibration": training,
        "held_out": holdout,
        "note": "样本约束不保证线上精度。此报告不自动修改生产阈值；默认仍全量慢系统核验。",
    }


def calibrate_file(path: Path, output: Path):
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    result = calibrate(rows)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def collect_probabilities(snapshot: Snapshot, config: Settings, as_of: date, output: Path):
    """Collect real first-stage probabilities for annotation; never fabricate human truth."""
    import httpx

    health = (
        httpx.get(config.fast_url.removesuffix("v1/") + "health", timeout=5, trust_env=False)
        .raise_for_status()
        .json()
    )
    if health["profile"] != config.profile or config.profile != "live":
        raise ValueError("概率采集要求真实 Laya 服务；演示规则不能校准真实模型")
    if as_of not in snapshot.calendar:
        raise ValueError("截止日不在交易日历内")
    documents = snapshot.visible_documents(as_of, [c.symbol for c in snapshot.companies])
    documents = [
        d for d in documents if d.extraction == "complete" and 0 < len(d.text) <= config.max_document_chars
    ]
    by_id = {d.id: d for d in documents}
    con, _ = native_connection(config, "fast")
    try:
        con.execute(
            "CREATE TEMP TABLE annotation_docs(id VARCHAR, symbol VARCHAR, role VARCHAR, text VARCHAR, "
            "published_at VARCHAR, disclosed_on DATE, available_at TIMESTAMPTZ)"
        )
        if documents:
            con.executemany(
                "INSERT INTO annotation_docs VALUES (?,?,?,?,?,?,?)",
                [
                    [
                        d.id,
                        d.symbol,
                        d.role,
                        d.text,
                        d.published_at,
                        d.disclosure_day(),
                        d.available_at(snapshot.calendar),
                    ]
                    for d in documents
                ],
            )
        sql = f"""SELECT p.id, u.id, jev_probability({sql_string(MATCH_CONDITION)},
            struct_pack(symbol := p.symbol, published_at := p.published_at, text := p.text),
            struct_pack(symbol := u.symbol, published_at := u.published_at, text := u.text))
            FROM annotation_docs p JOIN annotation_docs u ON p.role='plan' AND u.role='update'
            AND p.symbol=u.symbol AND {PLAN_PRECEDES_UPDATE}"""
        predictions = con.execute(sql).fetchall()
        stats_cursor = con.execute("SELECT * FROM jevdb_stats()")
        stats = dict(zip([col[0] for col in stats_cursor.description], stats_cursor.fetchone()))
    finally:
        con.close()
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8") as file:
        for plan_id, update_id, probability in predictions:
            plan, update = by_id[plan_id], by_id[update_id]
            group = plan.symbol + ":" + ("/".join(plan.plan_keys) if plan.plan_keys else plan.sha256)
            row = {
                "snapshot_sha256": snapshot.digest,
                "dataset_kind": snapshot.kind,
                "as_of": as_of.isoformat(),
                "model_revision": MODEL_REVISION,
                "condition": MATCH_CONDITION,
                "plan_id": plan_id,
                "update_id": update_id,
                "plan_group": group,
                "probability": probability,
                "split": "unassigned",
                "truth": None,
                "evidence": "",
                "plan_text": plan.text,
                "update_text": update.text,
                "source_urls": [plan.source_url, update.source_url],
            }
            row["decision_sha256"] = sha256(
                json.dumps(
                    [
                        MATCH_CONDITION,
                        plan.symbol,
                        plan.text,
                        plan.published_at,
                        update.symbol,
                        update.text,
                        update.published_at,
                    ],
                    ensure_ascii=False,
                ).encode("utf-8")
            ).hexdigest()
            file.write(json.dumps(row, ensure_ascii=False) + "\n")
    output.with_suffix(".stats.json").write_text(
        json.dumps({"sql": sql, "stats": stats}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return {"items": len(predictions), "output": str(output), "status": "awaiting_human_annotation"}
