import json
from datetime import date

import pytest

from jevstock.config import ROOT, Settings
from jevstock.experiments import benchmark, latest_benchmark, load_labels, metrics
from jevstock.research import ResearchEngine


def test_reference_is_complete_bound_and_includes_positive_negative_pairs(snapshot, tmp_path):
    source = ROOT / "data/evaluation/repurchase-labels.json"
    labels = load_labels(source, snapshot, date(2026, 10, 15))
    assert len(labels["labels"]) == 24 and sum(r["truth"] for r in labels["labels"]) == 6
    with pytest.raises(ValueError, match="快照与截止日"):
        load_labels(source, snapshot, date(2026, 10, 14))
    single_company = labels | {
        "labels": [row for row in labels["labels"] if (row["plan_id"], row["update_id"]) == ("p-b1", "u-b1")]
    }
    scoped = tmp_path / "one-company.json"
    scoped.write_text(json.dumps(single_company), encoding="utf-8")
    assert load_labels(scoped, snapshot, date(2026, 10, 15), symbols=["600101"]) == single_company
    labels["labels"].pop()
    broken = tmp_path / "labels.json"
    broken.write_text(json.dumps(labels), encoding="utf-8")
    with pytest.raises(ValueError, match="完整候选"):
        load_labels(broken, snapshot, date(2026, 10, 15))
    assert metrics({1, 2}, {1, 3})["f1"] == 0.5


@pytest.mark.parametrize("pruned_status", ["completed", "partial"])
def test_benchmark_compares_pair_ids_even_with_equal_match_counts(
    pruned_status, snapshot, tmp_path, monkeypatch
):
    def model_run(_self, _snapshot, _task, mode, *, enrich):
        assert not enrich
        event = {"plan_id": "p-a1", "update_id": "u-a1-copy" if mode == "full" else "u-a1"}
        return {
            "id": mode,
            "status": pruned_status if mode == "full" else "completed",
            "queries": [{"stats": [{"pairs": 2 if mode == "full" else 4}], "result_rows": [event]}],
            "events": [event],
            "pending": [],
            "error": None,
            "elapsed_ms": 10,
        }

    monkeypatch.setattr(ResearchEngine, "run", model_run)
    report = benchmark(snapshot, Settings(root=tmp_path), date(2026, 10, 14), repeats=1, symbols=["600100"])
    assert report["pruning_comparisons"] == [
        {
            "repeat": 0,
            "cascade_input_pairs": 4,
            "pruned_input_pairs": 2,
            "only_cascade": [("p-a1", "u-a1")] if pruned_status == "completed" else None,
            "only_pruned": [("p-a1", "u-a1-copy")] if pruned_status == "completed" else None,
        }
    ]


def test_saved_comparison_requires_the_same_snapshot_profile_day_and_securities(tmp_path):
    scope = {"snapshot": "hash", "profile": "live", "as_of": "2024-06-14", "symbols": ["600104"]}
    report = scope | {"results": [{"mode": "full"}], "pruning_comparisons": [{"repeat": 0}]}
    (tmp_path / "benchmark-good.json").write_text(json.dumps(report), encoding="utf-8")
    (tmp_path / "benchmark-truncated.json").write_text('{"results":', encoding="utf-8")
    (tmp_path / "benchmark-old.json").write_text(json.dumps(scope | {"results": [{}]}), encoding="utf-8")

    assert latest_benchmark(tmp_path, **scope) == report
    for field, other in [
        ("snapshot", "other"),
        ("profile", "fixture"),
        ("as_of", "2024-06-07"),
        ("symbols", ["600100"]),
    ]:
        assert latest_benchmark(tmp_path, **(scope | {field: other})) is None
