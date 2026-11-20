import json
from datetime import date

import pytest

from jevstock import evaluation_data
from jevstock.experiments import load_labels
from jevstock.ingest import fetch_announcement


def test_real_evaluation_annotation_contract(prepared_evaluation):
    root, receipt = prepared_evaluation
    _, snapshot = evaluation_data.load_study(root)
    folder = evaluation_data.study_folder(root)
    assert receipt["documents"] == 9 and receipt["companies"] == 2
    assert receipt["cutoffs"] == {
        "2024-09-27": {"pairs": 15, "positives": 5},
        "2024-09-30": {"pairs": 18, "positives": 6},
    }
    early = load_labels(folder / "labels-2024-09-27.json", snapshot, date(2024, 9, 27))
    late = load_labels(folder / "labels-2024-09-30.json", snapshot, date(2024, 9, 30))
    assert "wuxi-third-result" not in {row["update_id"] for row in early["labels"]}
    pairs = {(row["plan_id"], row["update_id"]): row["truth"] for row in late["labels"]}
    assert pairs["wuxi-third-plan", "wuxi-third-result"] is True
    assert pairs["wuxi-second-plan", "wuxi-third-result"] is False

    path = folder / "snapshot.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["announcements"][0]["published_at"] = "2024-01-15"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="与审定清单不同"):
        evaluation_data.load_study(root)


def test_pinned_announcement_refuses_corrupt_cached_pdf(tmp_path):
    locked = "f" * 64
    (tmp_path / f"{locked}.pdf").write_bytes(b"%PDF-corrupted")
    with pytest.raises(ValueError, match="SHA256 不符"):
        fetch_announcement("https://static.cninfo.com.cn/test.pdf", {}, tmp_path, expected_pdf_sha256=locked)
