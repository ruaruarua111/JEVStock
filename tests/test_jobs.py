import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from jevstock.jobs import Jobs
from jevstock.models import CodexRunner, ModelError
from jevstock.server import create_app


def wait_for(jobs, key, status):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        row = jobs.view(key)
        if row["status"] == status:
            return row
        time.sleep(0.01)
    pytest.fail(f"Job did not reach {status}: {row}")


def test_model_queue_does_not_block_calculation_and_queued_cancel(tmp_path):
    entered, release = threading.Event(), threading.Event()
    jobs = Jobs(tmp_path)

    def model(progress):
        entered.set()
        assert release.wait(3)
        progress("semantic_join", 1, 6, research_id="test-run")
        return {"ok": True}

    try:
        first = jobs.submit("research", {"as_of": "2024-06-07"}, model, "model-1", lane="model")
        assert entered.wait(3)
        duplicate = jobs.submit("research", first["inputs"], model, "double-click", lane="model")
        assert duplicate["id"] == first["id"]
        queued = jobs.submit("research", {"as_of": "2024-06-14"}, model, "model-2", lane="model")
        assert jobs.view(queued["id"])["queue_ahead"] == 1
        quick = jobs.submit("backtest", {"research_from": "saved"}, lambda _: "done", "quick")
        assert wait_for(jobs, quick["id"], "succeeded")["result"] == "done"
        assert jobs.get(first["id"])["status"] == "running"
        assert jobs.cancel(queued["id"])["status"] == "cancelled"
        release.set()
        row = wait_for(jobs, first["id"], "succeeded")
        assert row["research_id"] == "test-run"
        assert "semantic_join" in [stage["stage"] for stage in row["history"]]
        assert row["duration_reference"]["samples"] == 1
    finally:
        release.set()
        jobs.close()


def test_running_cancel_stops_at_next_progress_and_restart_marks_orphan(tmp_path):
    entered, release = threading.Event(), threading.Event()
    jobs = Jobs(tmp_path)

    def operation(progress):
        entered.set()
        assert release.wait(3)
        progress("saving")
        pytest.fail("Cancelled operation must not commit a result")

    row = jobs.submit("research", {}, operation, "cancel", lane="model")
    assert entered.wait(3)
    assert jobs.cancel(row["id"])["status"] == "cancelling"
    release.set()
    assert "result" not in wait_for(jobs, row["id"], "cancelled")
    jobs.close()
    path = tmp_path / f"{row['id']}.json"
    stale = json.loads(path.read_text())
    stale.update(status="running", owner_pid=99999999, owner_start="impossible")
    path.write_text(json.dumps(stale))
    restarted = Jobs(tmp_path)
    try:
        assert restarted.get(row["id"])["status"] == "interrupted"
    finally:
        restarted.close()


def test_model_activity_is_authenticated_and_does_not_expose_text(tmp_path):
    entered, release = threading.Event(), threading.Event()

    class Fast:
        def predict(self, state, questions):
            entered.set()
            assert release.wait(3)
            return {"answers": {"q": {"noul": 0.9}}}

    app = create_app("fixture", "local-secret", fast=Fast(), audit_path=tmp_path / "calls.jsonl")
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as pool:
        headers = {"Authorization": "Bearer local-secret"}
        request = pool.submit(
            client.post,
            "/runs/test/v1/systemone",
            headers=headers,
            json={"state": "private filing text", "questions": {"q": {"type": "noul"}}},
        )
        try:
            assert entered.wait(3)
            assert client.get("/runs/test/status").status_code == 401
            status = client.get("/runs/test/status", headers=headers).json()
            assert status["current"]["stage"] == "fast"
            assert status["current"]["items"] == 1
            assert "private filing text" not in json.dumps(status)
            assert client.post("/runs/test/cancel", headers=headers, json={}).status_code == 200
        finally:
            release.set()
        assert request.result().status_code == 422
        status = client.get("/runs/test/status", headers=headers).json()
        assert status["cancel_requested"] and status["fast_completed"] == 0


def test_failed_research_keeps_diagnostics_without_becoming_success(tmp_path):
    jobs = Jobs(tmp_path)
    try:
        report = {"status": "failed", "research_id": "failed-run", "error": "核验服务不可用"}
        row = jobs.submit("research", {"cutoff": "early"}, lambda _: report, "failed-report")
        failed = wait_for(jobs, row["id"], "failed")
        assert failed["result"] == report and failed["error"] == report["error"]
        # 有待核验项仍是有效研究输出，不能和模型执行失败混为一类。
        partial = jobs.submit(
            "research", {"cutoff": "late"}, lambda _: {"status": "partial"}, "partial-report"
        )
        assert wait_for(jobs, partial["id"], "succeeded")["result"]["status"] == "partial"
    finally:
        jobs.close()


def test_codex_reports_retry_and_keeps_one_process(monkeypatch, tmp_path):
    from test_contracts import schema

    stages, prompts, processes = [], [], []

    class Process:
        returncode = 0

        def __init__(self, command, **kwargs):
            processes.append(self)
            self.output = tmp_path / "answer-copy"
            self.real_output = command[command.index("--output-last-message") + 1]

        def communicate(self, prompt=None, timeout=None):
            prompts.append(prompt)
            if len(prompts) == 1:
                raise __import__("subprocess").TimeoutExpired(
                    "codex",
                    timeout,
                    output=b'{"type":"thread.started"}\n',
                    stderr=b"Reconnecting after stream disconnected\n",
                )
            from pathlib import Path

            Path(self.real_output).write_text('{"answers":[true,false]}')
            return '{"type":"turn.completed"}\n', ""

    monkeypatch.setattr("jevstock.models.subprocess.Popen", Process)
    runner = CodexRunner(executable="test-codex", work_root=tmp_path / "work")
    assert runner.decide([], schema("boolean"), progress=stages.append).value["answers"] == [True, False]
    assert len(processes) == 1 and prompts[1] is None
    assert "retrying_connection" in stages


def test_codex_timeout_terminates_only_its_own_process(monkeypatch, tmp_path):
    killed = []
    process = SimpleNamespace(pid=54321, returncode=None, poll=lambda: None, communicate=lambda: ("", ""))
    clock = iter([0, 2])
    monkeypatch.setattr("jevstock.models.subprocess.Popen", lambda *_a, **_kw: process)
    monkeypatch.setattr("jevstock.models.time.monotonic", lambda: next(clock))
    monkeypatch.setattr("jevstock.models.os.killpg", lambda pid, _: killed.append(pid))
    runner = CodexRunner(executable="test-codex", timeout=1, work_root=tmp_path)
    with pytest.raises(ModelError, match="超过 1 秒"):
        runner.decide([], {})
    assert killed == [54321]


def test_codex_continuous_reconnect_has_a_shorter_deadline(monkeypatch, tmp_path):
    clock, killed = [0], []

    class Process:
        pid, returncode = 54321, None

        def poll(self):
            return None

        def communicate(self, prompt=None, timeout=None):
            if timeout is None:
                return "", ""
            clock[0] = 1 if clock[0] == 0 else 46
            raise __import__("subprocess").TimeoutExpired("codex", timeout, stderr=b"Reconnecting\n")

    monkeypatch.setattr("jevstock.models.subprocess.Popen", lambda *_a, **_kw: Process())
    monkeypatch.setattr("jevstock.models.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("jevstock.models.os.killpg", lambda pid, _: killed.append(pid))
    runner = CodexRunner(executable="test-codex", timeout=240, work_root=tmp_path)
    with pytest.raises(ModelError, match="连续重试超过 45 秒"):
        runner.decide([], {})
    assert killed == [54321] and clock[0] < runner.timeout
