import json
import os

from jevstock.research import latest_workspace_report


def test_restore_respects_snapshot_profile_account_time_and_research_completion(tmp_path, snapshot):
    def save(name, timestamp, **overrides):
        report = {
            "id": name,
            "snapshot": {"sha256": snapshot.digest},
            "profile": "live",
            "mode": "full",
            "enriched": True,
            "status": "completed",
            "task": {"as_of": "2026-10-14"},
            "events": [],
            **overrides,
        }
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps(report), encoding="utf-8")
        os.utime(path, (timestamp, timestamp))
        return report

    valid = save("valid", 1)
    save("different-data", 2, snapshot={"sha256": "different"})
    save("fixture", 3, profile="fixture")
    failed = save("failed", 4, status="failed")
    save("benchmark", 5, enriched=False)
    future = save("future", 6, task={"as_of": "2026-10-16"})
    (tmp_path / "incomplete.json").write_text('{"id":', encoding="utf-8")
    assert latest_workspace_report(tmp_path, snapshot, "live", "2026-10-14") == valid
    assert latest_workspace_report(tmp_path, snapshot, "live") == future
    assert latest_workspace_report(tmp_path, snapshot, "live", "2026-10-13") is None
    assert latest_workspace_report(tmp_path, snapshot, "live", "2026-10-14", "failed") == failed


def test_legacy_native_report_restores_but_benchmark_does_not(tmp_path, snapshot):
    report = {
        "id": "legacy",
        "snapshot": {"sha256": snapshot.digest},
        "profile": "live",
        "mode": "full",
        "status": "completed",
        "task": {"as_of": "2026-10-14"},
        "events": [{"status": "待核验"}],
        "queries": [{"tool": "jevdb.semantic_join"}],
    }
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    assert latest_workspace_report(tmp_path, snapshot, "live") is None
    report["queries"].append({"tool": "jevdb.verify.已完成"})
    path.write_text(json.dumps(report), encoding="utf-8")
    assert latest_workspace_report(tmp_path, snapshot, "live") == report
