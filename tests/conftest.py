import json
import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

import httpx
import pytest

from jevstock import evaluation_data
from jevstock.config import ROOT, Settings
from jevstock.data import Announcement, demo_snapshot


@pytest.fixture
def snapshot():
    return demo_snapshot()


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


@pytest.fixture
def server_factory(tmp_path):
    @contextmanager
    def start(failure=False):
        folder = tmp_path / ("failed-server" if failure else "server")
        folder.mkdir(exist_ok=True)
        (folder / "runtime").mkdir(exist_ok=True)
        (folder / "runtime" / "local-token").write_text("integration-local")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
        if failure:
            env["FIXTURE_FAILURE"] = "1"
        proc = subprocess.Popen(
            [sys.executable, str(Path(__file__).parent / "serve_fixture.py"), str(port), str(folder)],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        try:
            for _ in range(150):
                if proc.poll() is not None:
                    raise RuntimeError(proc.stderr.read().decode())
                try:
                    httpx.get(
                        f"http://127.0.0.1:{port}/health", timeout=0.2, trust_env=False
                    ).raise_for_status()
                    break
                except httpx.HTTPError:
                    time.sleep(0.1)
            else:
                raise RuntimeError("test inference server did not start")
            yield Settings(
                root=folder,
                fast_url=f"http://127.0.0.1:{port}/v1/",
                slow_url=f"http://127.0.0.1:{port}/v1/",
                timeout=5,
            )
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            proc.stderr.close()

    return start
