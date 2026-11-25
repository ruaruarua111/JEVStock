"""Compare two filing screens on the same labelled historical cutoffs."""

from .data import Snapshot
from .evaluation_data import EvaluationManifest, build_labels
from .experiments import validate_labels
from .repurchase_replay import PAIR_SQL, replay_announcements, screening_sets


def audit_screening_timeline(manifest: EvaluationManifest, snapshot: Snapshot) -> dict:
    symbols = [company.symbol for company in snapshot.companies]
    dates = []
    for as_of in manifest.cutoffs:
        labels = build_labels(manifest, snapshot, as_of)
        validate_labels(labels, snapshot, as_of, symbols=symbols)
        replay = replay_announcements(snapshot, as_of, symbols)
        candidates = screening_sets(replay)

        # 同一日期的两种规则共用候选，查完才拿人工标注核对有没有漏筛。
        positives = {(row["plan_id"], row["update_id"]) for row in labels["labels"] if row["truth"]}
        screens = {
            method: {
                "retained": len(candidates[method]),
                "missed_verified": len(positives - candidates[method]),
                "other_retained": len(candidates[method] - positives),
            }
            for method in ("registered_keys", "source_evidence")
        }
        changed_pairs = []
        for pair in replay.pairs:
            if pair.v12_kept == pair.evidence_kept:
                continue
            changed_pairs.append(
                {
                    "plan_id": pair.plan_id,
                    "update_id": pair.update_id,
                    "verified": (pair.plan_id, pair.update_id) in positives,
                    "registered_keys_kept": pair.v12_kept,
                    "source_evidence_kept": pair.evidence_kept,
                    "chronology_pass": pair.time_pass,
                    "source_reference_pass": pair.reference_pass,
                    "resolved_plan_id": replay.updates[pair.update_id].plan_id,
                }
            )
        dates.append(
            {
                "as_of": as_of.isoformat(),
                "all_pairs": len(candidates["all"]),
                "same_company_pairs": sum(pair.same_company for pair in replay.pairs),
                "verified_pairs": len(positives),
                "screens": screens,
                "changed_pairs": changed_pairs,
            }
        )
    return {
        "study": manifest.id,
        "snapshot_sha256": snapshot.digest,
        "symbols": symbols,
        "sql": PAIR_SQL,
        "dates": dates,
    }
