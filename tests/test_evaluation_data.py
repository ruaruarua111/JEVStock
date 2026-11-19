import json
from datetime import date
from hashlib import sha256

import pytest

from jevstock import evaluation_data
from jevstock.config import ROOT
from jevstock.data import Announcement
from jevstock.experiments import load_labels
from jevstock.ingest import fetch_announcement


@pytest.fixture
def prepared_evaluation(tmp_path, monkeypatch):
    manifest = evaluation_data.read_manifest(ROOT).model_dump(mode="json")
    documents = {doc["id"]: doc for doc in manifest["documents"]}
    texts = {doc_id: f"单元测试文本 {doc_id}\n{doc['key_evidence']}" for doc_id, doc in documents.items()}
    for doc_id, doc in documents.items():
        doc["text_sha256"] = sha256(texts[doc_id].encode()).hexdigest()
    spec = tmp_path / "data" / "evaluation" / "multi-issuer-2024.json"
    spec.parent.mkdir(parents=True)
    spec.write_text(json.dumps(manifest), encoding="utf-8")

    def extract(url, metadata, _raw_dir, *, expected_pdf_sha256, refresh):
        doc = documents[metadata["id"]]
        assert expected_pdf_sha256 == doc["pdf_sha256"] and not refresh
        return Announcement(**metadata, text=texts[doc["id"]], source_url=url)

    monkeypatch.setattr(evaluation_data, "fetch_announcement", extract)
    return tmp_path, evaluation_data.prepare_study(tmp_path)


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
