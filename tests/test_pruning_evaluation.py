import json
from datetime import date

import pytest
from streamlit.testing.v1 import AppTest

import jevstock.config as config_module
from jevstock.config import ROOT, Settings
from jevstock.data import Snapshot
from jevstock.evaluation_data import build_labels, load_study
from jevstock.pruning_evaluation import audit_pruning


def test_native_pruning_reports_both_false_removal_and_retained_negative(prepared_evaluation):
    root, _ = prepared_evaluation
    manifest, snapshot = load_study(root)
    day = date(2024, 9, 30)
    report = audit_pruning(snapshot, day, build_labels(manifest, snapshot, day), max_document_chars=7000)
    assert report["counts"] == {
        "initial": 18,
        "after_company": 10,
        "after_plan_key": 6,
        "labelled_positive": 6,
        "positive_removed": 0,
        "negative_retained": 0,
    }
    assert {p["removed_by"] for p in report["pairs"]} == {None, "company", "plan_key"}
    assert all(p["retained"] for p in report["pairs"] if p["truth"] and p["plan_id"].startswith("saic"))

    long_payload = snapshot.model_dump(mode="json")
    long_document = next(doc for doc in long_payload["announcements"] if doc["id"] == "wuxi-third-result")
    long_document["text"] += "补充段落" * 2000
    long_document["sha256"] = ""
    long_snapshot = Snapshot.model_validate(long_payload)
    long_labels = build_labels(manifest, long_snapshot, day)
    assert audit_pruning(long_snapshot, day, long_labels)["counts"] == report["counts"]
    with pytest.raises(ValueError, match="正文预算"):
        audit_pruning(long_snapshot, day, long_labels, max_document_chars=7000)

    payload = snapshot.model_dump(mode="json")
    bad = next(doc for doc in payload["announcements"] if doc["id"] == "wuxi-third-result")
    bad["key_evidence"] = "错录的方案编号 2024-021"
    bad["plan_keys"] = ["2024-021"]
    bad["text"] += "\n" + bad["key_evidence"]
    bad["sha256"] = ""
    changed = Snapshot.model_validate(payload)
    report = audit_pruning(changed, day, build_labels(manifest, changed, day), max_document_chars=7000)
    assert report["counts"]["positive_removed"] == report["counts"]["negative_retained"] == 1


def test_evaluation_page_switches_dates_from_the_same_source(prepared_evaluation, monkeypatch):
    root, _ = prepared_evaluation
    config = Settings(root=root)
    monkeypatch.setattr(config_module, "settings", lambda: config)
    manifest, snapshot = load_study(root)
    day = date(2024, 9, 30)
    runs = config.runtime / "experiments"
    runs.mkdir(parents=True)
    experiment = {
        "snapshot": snapshot.digest,
        "as_of": day.isoformat(),
        "profile": "live",
        "symbols": ["600104", "603259"],
        "labels": build_labels(manifest, snapshot, day),
        "pruning_comparisons": [{"repeat": 0}],
        "results": [
            {
                "repeat": 0,
                "mode": "full",
                "status": "completed",
                "elapsed_ms": 1000,
                "slow_http_calls": 1,
                "quality_after_invariant_checks": {"fp": 0, "fn": 1},
            }
        ],
    }
    (runs / "benchmark-labelled.json").write_text(json.dumps(experiment), encoding="utf-8")
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=40)
    app.query_params["view"] = "evaluation"
    app.run()
    assert not app.exception and not app.error
    assert app.title[0].value == "真实公告配对评测"
    assert [m.value for m in app.metric] == ["18", "10", "6", "0"]
    assert app.get("vega_lite_chart")
    assert app.dataframe[0].value.shape == (3, 6)
    assert app.dataframe[1].value["漏配"].tolist() == [1]
    next(box for box in app.selectbox if box.label.startswith("截至日")).set_value(date(2024, 9, 27)).run()
    assert not app.exception and not app.error
    assert [m.value for m in app.metric] == ["15", "8", "5", "0"]
    assert app.dataframe[0].value.shape == (3, 5)
    assert len(app.dataframe) == 1
