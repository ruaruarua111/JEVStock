import json
from datetime import date

import pytest

from jevstock.config import ROOT
from jevstock.experiments import load_labels, metrics


def test_reference_is_complete_bound_and_includes_positive_negative_pairs(snapshot, tmp_path):
    source = ROOT / "data/evaluation/repurchase-labels.json"
    labels = load_labels(source, snapshot, date(2026, 10, 15))
    assert len(labels["labels"]) == 24 and sum(r["truth"] for r in labels["labels"]) == 6
    with pytest.raises(ValueError, match="快照与截止日"):
        load_labels(source, snapshot, date(2026, 10, 14))
    labels["labels"].pop()
    broken = tmp_path / "labels.json"
    broken.write_text(json.dumps(labels), encoding="utf-8")
    with pytest.raises(ValueError, match="完整候选"):
        load_labels(broken, snapshot, date(2026, 10, 15))
    assert metrics({1, 2}, {1, 3})["f1"] == 0.5
