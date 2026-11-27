"""Malformed uploads must be input errors, not partial imports or HTTP 500s."""

import base64
import io

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from test_decisions import new_company_market

from jevstock.api import create_business_app
from jevstock.config import Settings
from jevstock.repository import Repository


def pdf_bytes(*, encrypted=False, empty=False):
    writer = PdfWriter()
    if not empty:
        writer.add_blank_page(width=72, height=72)
    if encrypted:
        writer.encrypt("private-test-password")
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def upload(raw, **extra):
    snapshot = new_company_market()
    metadata = {
        "id": "test-pdf",
        "symbol": snapshot.companies[0].symbol,
        "role": "plan",
        "title": "人工测试 PDF，不是真实公告",
        "published_at": str(snapshot.calendar[0]),
        "precision": "day",
        "source_url": "https://www.sse.com.cn/test.pdf",
        **extra,
    }
    return {
        "manifest": snapshot.model_dump(mode="json", exclude={"announcements"}),
        "files": [{"metadata": metadata, "data_base64": base64.b64encode(raw).decode()}],
    }


@pytest.mark.parametrize("kind", ["truncated", "encrypted", "empty", "text", "extraction", "bad_hash"])
def test_pdf_input_errors_preserve_existing_data_and_do_not_cache_raw_file(tmp_path, kind):
    original = Repository(tmp_path).put(new_company_market().model_dump(mode="json"))
    raw = pdf_bytes(encrypted=kind == "encrypted", empty=kind == "empty")
    if kind == "truncated":
        raw = raw[:80]
    extra = (
        {kind: "provided-by-client"}
        if kind in {"text", "extraction"}
        else {"sha256": "f" * 64}
        if kind == "bad_hash"
        else {}
    )
    with TestClient(create_business_app(Settings(root=tmp_path), "test")) as client:
        client.headers["Authorization"] = "Bearer test"
        response = client.post("/api/v1/dataset-imports/pdf", json=upload(raw, **extra))
        assert response.status_code == 400
        error = response.json()["error"]
        assert error["code"] == "invalid_input" and error["message"]
        assert [row["key"] for row in client.get("/api/v1/datasets").json()["datasets"]] == [original["key"]]
        assert not list((tmp_path / "data/local/raw").glob("*"))


def test_readable_pdf_without_extractable_text_is_preserved_but_not_research_ready(tmp_path):
    with TestClient(create_business_app(Settings(root=tmp_path), "test")) as client:
        client.headers["Authorization"] = "Bearer test"
        response = client.post("/api/v1/dataset-imports/pdf", json=upload(pdf_bytes()))
        assert response.status_code == 200
        summary = response.json()
        assert not summary["research_available"]
        assert summary["research_capability"]["status"] == "unavailable"
        assert summary["research_capability"]["excluded_documents"][0]["reason"] == "incomplete"
        saved = client.get(f"/api/v1/datasets/{summary['key']}/snapshot").json()
        assert saved["announcements"][0]["extraction"] == "failed"
        assert len(list((tmp_path / "data/local/raw").glob("*.pdf"))) == 1
