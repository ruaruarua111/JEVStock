"""Business API contracts, job idempotency and end-to-end non-model backtests."""

from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient
from test_decisions import new_company_market

from jevstock.api import create_business_app
from jevstock.config import Settings
from jevstock.repository import Repository


@pytest.mark.parametrize("selection", [{}, {"research_provider": "auto", "research_inference": "direct"}])
def test_backtest_api_passes_research_selection_without_changing_legacy_defaults(
    tmp_path, monkeypatch, selection
):
    with TestClient(create_business_app(Settings(root=tmp_path), "local")) as client:
        client.headers["Authorization"] = "Bearer local"
        received = []

        def backtest(*args):
            received.append(args)
            return {"id": "f" * 32, "dataset_key": "dataset"}

        monkeypatch.setattr(client.app.state.service, "backtest", backtest)
        queued = client.post(
            "/api/v1/backtests",
            json={
                "dataset_key": "dataset",
                "symbols": ["600100"],
                "start": "2026-10-12",
                "end": "2026-10-23",
                "request_key": "selection",
                **selection,
            },
        )
        job = finished(client, queued.json()["id"])
        assert job["status"] == "succeeded"
        assert received[0][-2:] == (
            selection.get("research_provider", "codex"),
            selection.get("research_inference", "cascade"),
        )


def test_agent_settings_follow_model_task_guard_and_authentication(tmp_path, monkeypatch):
    with TestClient(create_business_app(Settings(root=tmp_path), "local")) as client:
        payload = {
            "priority": ["gpt_astra"],
            "gpt_astra": {"model": "gpt-6-astra", "reasoning_effort": "max"},
        }
        assert client.post("/api/v1/model-agent-settings", json=payload).status_code == 401
        client.headers["Authorization"] = "Bearer local"
        saved = client.post("/api/v1/model-agent-settings", json=payload)
        assert saved.status_code == 200
        public = client.get("/api/v1/model-settings").json()["agent_pool"]
        assert public["priority"] == ["gpt_astra"]
        monkeypatch.setattr(
            client.app.state.service.jobs, "list", lambda: [{"lane": "model", "status": "running"}]
        )
        rejected = client.post("/api/v1/model-agent-settings", json={"priority": []})
        assert rejected.status_code == 400 and "尚未结束" in rejected.json()["error"]["message"]
        assert client.get("/api/v1/model-settings").json()["agent_pool"] == public


def test_astra_connection_test_uses_pool_revision_and_probe_budget(tmp_path, monkeypatch):
    import httpx

    calls = []

    def post(url, **kwargs):
        calls.append((url, kwargs))
        return httpx.Response(
            200, json={"provider": "gpt_astra", "model": "gpt-6-astra", "reasoning_effort": "max"}
        )

    monkeypatch.setattr("jevstock.api.httpx.post", post)
    with TestClient(create_business_app(Settings(root=tmp_path), "local")) as client:
        client.headers["Authorization"] = "Bearer local"
        revision = client.get("/api/v1/model-settings").json()["agent_pool"]["revision"]
        queued = client.post("/api/v1/model-tests/gpt_astra", json={"request_key": "astra-probe"})
        assert queued.status_code == 202
        job = finished(client, queued.json()["id"])
        assert job["status"] == "succeeded" and job["result"]["reasoning_effort"] == "max"
        saved = client.app.state.service.jobs.get(job["id"])
        assert saved["inputs"]["settings_revision"] == revision
        assert calls[0][0].endswith("/providers/gpt_astra/probe") and calls[0][1]["timeout"] == 280


def finished(client, job_id):
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        row = client.get(f"/api/v1/jobs/{job_id}").json()
        if row["status"] in {"succeeded", "failed", "interrupted", "cancelled"}:
            return row
        time.sleep(0.05)
    raise AssertionError("business job did not finish")


def test_cancelled_research_keeps_diagnostics_available_in_task_list(tmp_path, snapshot):
    import threading

    with TestClient(create_business_app(Settings(root=tmp_path), "local")) as client:
        client.headers["Authorization"] = "Bearer local"
        service = client.app.state.service
        service.repo.put(snapshot.model_dump(mode="json"))
        report = {
            "id": "c" * 32,
            "profile": "fixture",
            "status": "failed",
            "error": "用户取消了任务",
            "snapshot": {"sha256": snapshot.digest},
            "task": {"as_of": "2026-10-14", "symbols": ["600101"]},
            "events": [],
            "model_calls": [{"success": False, "accepted": False}],
            "agent_route": {"configuration_sha256": "a" * 64, "attempt_count": 1},
        }
        service.repo.save_run("runs", report)
        ready, release = threading.Event(), threading.Event()

        def operation(progress):
            progress("saving_research")
            ready.set()
            assert release.wait(10)
            return service._research_result(snapshot, report)

        queued = service.jobs.submit(
            "research", {"dataset_key": snapshot.digest}, operation, "cancelled-research"
        )
        try:
            assert ready.wait(10)
            cancelled = client.post(f"/api/v1/jobs/{queued['id']}/cancel").json()
            assert cancelled["status"] == "cancelling"
        finally:
            release.set()
        job = finished(client, queued["id"])
        assert job["status"] == "cancelled" and job["result"]["status"] == "failed"
        row = next(row for row in client.get("/api/v1/jobs").json()["jobs"] if row["id"] == job["id"])
        assert row["status"] == "cancelled" and row["result_available"]
        restored = client.get(f"/api/v1/research-runs/{report['id']}/facts").json()
        assert restored["facts"] == [] and restored["agent_route"] == report["agent_route"]
        assert restored["diagnostics"]["model_calls"] == report["model_calls"]


def test_auto_backtest_freezes_configuration_and_replay_preserves_sources(tmp_path, snapshot, monkeypatch):
    from copy import deepcopy

    from jevstock.application import Application
    from jevstock.decisions import StrategyParams

    service = Application(Settings(root=tmp_path))
    service.repo.put(snapshot.model_dump(mode="json"))
    frozen = {"version": 1, "priority": ["deepseek", "gpt_astra"], "revision": "frozen"}
    received = []

    def research(key, symbols, day, *, progress, provider, inference, route_snapshot):
        received.append((provider, inference, deepcopy(route_snapshot)))
        run_id = f"{len(received):032x}"
        report = {
            "id": run_id,
            "profile": "fixture",
            "status": "completed",
            "events": [],
            "snapshot": {"sha256": snapshot.digest},
            "task": {"as_of": str(day), "symbols": symbols},
            "model_provider": provider,
            "inference_path": inference,
            "audit_contract_version": 2,
            "agent_route": {"configuration": deepcopy(frozen), "selected_agent": "gpt_astra"},
            "model_calls": [{"agent_id": "gpt_astra"}],
        }
        service.repo.save_run("runs", report)
        return {"research_id": run_id}

    def backtest(snapshot, folder, symbols, start, end, cash, params, events_at, progress, **kwargs):
        for day in snapshot.calendar:
            events_at(day)
        return {"id": folder.name, "dataset_key": snapshot.digest}

    monkeypatch.setattr(service, "research", research)
    monkeypatch.setattr(service, "facts_at", lambda *_: [])
    monkeypatch.setattr("jevstock.application.run_backtest", backtest)
    args = (
        snapshot.digest,
        ["600100"],
        snapshot.calendar[0],
        snapshot.calendar[-1],
        "100000",
        StrategyParams(),
        True,
        None,
    )
    try:
        result = service.backtest(*args, research_provider="auto", research_inference="direct")
        assert len(received) >= 2
        assert received[0] == ("auto", "direct", None)
        assert all(call == ("auto", "direct", frozen) for call in received[1:])
        assert result["reuse_contract"]["agent_pool"] == frozen
        assert any(row["reused"] for row in result["research_reuse"])
        assert all(
            source["agent_route"]["selected_agent"] == "gpt_astra"
            for source in result["research_sources"].values()
        )
        count = len(received)
        replay = service.backtest(*args, research_from=result["id"])
        assert len(received) == count and replay["new_model_calls"] == 0
        assert all(
            source["agent_route"]["configuration"] == frozen for source in replay["research_sources"].values()
        )
    finally:
        service.close()


def test_api_import_decision_account_conflict_and_job_recovery(tmp_path):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    (runtime / "local-token").write_text("test-business-token")
    snapshot = new_company_market()
    with TestClient(create_business_app(Settings(root=tmp_path), "test-business-token")) as client:
        assert client.get("/api/v1/health").status_code == 200
        assert client.get("/api/v1/datasets").status_code == 401
        client.headers["Authorization"] = "Bearer test-business-token"
        summary = client.post("/api/v1/dataset-imports", json={"snapshot": snapshot.model_dump(mode="json")})
        assert summary.status_code == 200
        key = summary.json()["key"]
        assert Repository(tmp_path).get(key).digest == snapshot.digest
        assert client.get("/api/v1/datasets").json()["datasets"][0]["companies"][0]["symbol"] == "600880"
        on = str(snapshot.calendar[12])
        decision = client.post(
            "/api/v1/decision-runs",
            json={
                "dataset_key": key,
                "symbols": ["600880"],
                "as_of": on,
                "use_events": False,
            },
        )
        assert decision.status_code == 200 and decision.json()["decisions"][0]["action"] == "buy"
        restored = client.get(f"/api/v1/decision-runs/{decision.json()['id']}")
        assert restored.json() == decision.json()
        state = client.post(
            "/api/v1/accounts", json={"dataset_key": key, "name": "API test", "on": on}
        ).json()
        quote = client.get(
            f"/api/v1/accounts/{state['id']}/quote", params={"dataset_key": key, "symbol": "600880"}
        ).json()
        assert quote["can_submit"] and quote["day"] == on and quote["account_version"] == state["version"]
        assert quote["lower_fen"] <= quote["close_fen"] <= quote["upper_fen"]
        assert "open" not in quote  # 下一交易日的开盘价不属于委托时已知信息。
        linked = client.post(
            "/api/v1/decision-runs",
            json={
                "dataset_key": key,
                "symbols": ["600880"],
                "as_of": on,
                "use_events": False,
                "account_id": state["id"],
            },
        ).json()
        body = {
            "dataset_key": key,
            "expected_day": state["day"],
            "expected_version": state["version"],
            "symbol": "600880",
            "side": "buy",
            "quantity": 100,
            "limit": snapshot.bar("600880", snapshot.calendar[12]).close,
            "request_key": "api-order",
            "decision_id": linked["id"],
        }
        first = client.post(f"/api/v1/accounts/{state['id']}/orders", json=body)
        assert first.status_code == 200
        assert (
            client.post(f"/api/v1/accounts/{state['id']}/orders", json=body).json()["id"]
            == first.json()["id"]
        )
        assert (
            client.post(
                f"/api/v1/accounts/{state['id']}/orders", json=dict(body, request_key="stale")
            ).status_code
            == 409
        )
        current = client.get(f"/api/v1/accounts/{state['id']}", params={"dataset_key": key}).json()
        stale = client.post(
            f"/api/v1/accounts/{state['id']}/orders",
            json=dict(body, request_key="old-decision", expected_version=current["version"]),
        )
        assert stale.status_code == 409 and "重新生成决策" in stale.json()["error"]["message"]
        backtest = {
            "dataset_key": key,
            "symbols": ["600880"],
            "start": str(snapshot.calendar[6]),
            "end": str(snapshot.calendar[16]),
            "with_events": False,
            "request_key": "same-experiment",
        }
        response = client.post("/api/v1/backtests", json=backtest)
        assert response.status_code == 202
        job_id = response.json()["id"]
        assert client.post("/api/v1/backtests", json=backtest).json()["id"] == job_id
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            job = client.get(f"/api/v1/jobs/{job_id}").json()
            if job["status"] in {"succeeded", "failed"}:
                break
            time.sleep(0.05)
        assert job["status"] == "succeeded", job
        result = client.get(f"/api/v1/backtests/{job['result']['backtest_id']}").json()
        assert len(result["groups"]) == 3
        assert result["event_research"] == "not_requested"
        assert client.post("/api/v1/backtests", json=dict(backtest, cash="50000")).status_code == 400
        assert client.get("/api/v1/decision-runs/..").status_code in {404, 400}
    saved = json.loads((runtime / "jobs" / f"{job_id}.json").read_text())
    assert saved["status"] == "succeeded"


def test_native_jevdb_research_restores_through_business_api(server_factory, snapshot):
    with server_factory() as config, TestClient(create_business_app(config, "integration-local")) as client:
        client.headers["Authorization"] = "Bearer integration-local"
        key = client.post(
            "/api/v1/dataset-imports", json={"snapshot": snapshot.model_dump(mode="json")}
        ).json()["key"]
        request = {
            "dataset_key": key,
            "symbols": ["600100", "600101"],
            "as_of": "2026-10-14",
            "request_key": "native-research",
        }
        queued = client.post("/api/v1/research-runs", json=request)
        assert queued.status_code == 202
        job = finished(client, queued.json()["id"])
        assert job["status"] == "succeeded", job
        result = job["result"]
        assert {f["state"] for f in result["facts"]} >= {"active", "completed", "terminated"}
        raw = client.get(f"/api/v1/research-runs/{result['research_id']}").json()
        assert raw["queries"] and raw["events"] and raw["model_calls"]
        assert client.get(f"/api/v1/research-runs/{result['research_id']}/facts").json() == result
        assert (
            client.get("/api/v1/records", params={"dataset_key": key}).json()["records"][0]["id"]
            == result["research_id"]
        )
        # 恢复只读同一份结果，不会建立新的研究或后台任务。
        assert len(client.get("/api/v1/jobs").json()["jobs"]) == 1
        direct_job = client.post(
            "/api/v1/research-runs", json=request | {"request_key": "direct-research", "inference": "direct"}
        ).json()
        direct = finished(client, direct_job["id"])
        assert direct["status"] == "succeeded", direct
        report = client.get(f"/api/v1/research-runs/{direct['result']['research_id']}").json()
        assert report["configuration"]["jevdb_backend"] == "llm"
        assert "jev_keys_overlap" in report["queries"][0]["sql"]
        assert report["model_calls"] and all(c["stage"] == "slow" for c in report["model_calls"])
        assert {f["state"] for f in direct["result"]["facts"]} == {f["state"] for f in result["facts"]}


def test_unknown_real_flags_fail_experiment_instead_of_producing_cash_curve(tmp_path):
    snapshot = new_company_market()
    snapshot.bars[12].special_treatment = None
    with TestClient(create_business_app(Settings(root=tmp_path), "test")) as client:
        client.headers["Authorization"] = "Bearer test"
        key = client.post(
            "/api/v1/dataset-imports", json={"snapshot": snapshot.model_dump(mode="json")}
        ).json()["key"]
        queued = client.post(
            "/api/v1/backtests",
            json={
                "dataset_key": key,
                "symbols": ["600880"],
                "start": str(snapshot.calendar[6]),
                "end": str(snapshot.calendar[16]),
                "with_events": False,
                "request_key": "unknown-flags",
            },
        )
        job = finished(client, queued.json()["id"])
        assert job["status"] == "failed" and "待核验" in job["error"]
        assert not list((tmp_path / "runtime/backtest-runs").glob("*.json"))


def test_failed_research_restores_diagnostics_but_cannot_supply_decisions(server_factory, snapshot):
    with (
        server_factory(failure=True) as config,
        TestClient(create_business_app(config, "integration-local")) as client,
    ):
        client.headers["Authorization"] = "Bearer integration-local"
        key = client.post(
            "/api/v1/dataset-imports", json={"snapshot": snapshot.model_dump(mode="json")}
        ).json()["key"]
        scope = {"dataset_key": key, "symbols": ["600100"], "as_of": "2026-10-14"}
        queued = client.post("/api/v1/research-runs", json=scope | {"request_key": "failed-research"}).json()
        job = finished(client, queued["id"])
        assert job["status"] == "failed"
        result = job["result"]
        raw = client.get(f"/api/v1/research-runs/{result['research_id']}").json()
        assert result["status"] == "failed" and result["error"] == raw["error"]
        assert job["error"] == raw["error"][:1500]
        assert result["facts"] == result["current_events"] == []
        assert result["diagnostics"] == {name: raw[name] for name in ("queries", "model_calls", "steps")}
        assert result["diagnostics"]["queries"] and result["diagnostics"]["model_calls"]
        assert client.get("/api/v1/jobs").json()["jobs"][0]["result_available"]
        audit = config.root / "calls.jsonl"
        # 恢复从磁盘读取同一报告，不新增研究、任务或模型调用。
        calls = audit.read_bytes()
        restored = client.get(f"/api/v1/research-runs/{result['research_id']}/facts")
        assert restored.status_code == 200 and restored.json() == result
        denied = client.post("/api/v1/decision-runs", json=scope | {"research_id": result["research_id"]})
        assert denied.status_code == 400 and "研究尚未成功" in denied.json()["error"]["message"]
        assert len(client.get("/api/v1/jobs").json()["jobs"]) == 1
        assert audit.read_bytes() == calls
    with TestClient(create_business_app(config, "integration-local")) as restarted:
        restarted.headers["Authorization"] = "Bearer integration-local"
        restored = restarted.get(f"/api/v1/research-runs/{result['research_id']}/facts")
        assert restored.status_code == 200 and restored.json() == result
        assert audit.read_bytes() == calls


def test_bad_dataset_does_not_hide_valid_inputs_and_pdf_error_is_readable(tmp_path):
    Repository(tmp_path).put(new_company_market().model_dump(mode="json"))
    (tmp_path / "data/local/broken.json").write_text("{", encoding="utf-8")
    with TestClient(create_business_app(Settings(root=tmp_path), "test")) as client:
        client.headers["Authorization"] = "Bearer test"
        listing = client.get("/api/v1/datasets").json()
        assert len(listing["datasets"]) == 1 and listing["errors"]
        response = client.post("/api/v1/dataset-imports/pdf", json={"manifest": {}, "files": [{}]})
        assert response.status_code == 400 and "PDF" in response.json()["error"]["message"]


def test_research_capability_respects_the_service_limit_on_import_list_and_detail(tmp_path, snapshot):
    with TestClient(create_business_app(Settings(root=tmp_path, max_document_chars=10), "test")) as client:
        client.headers["Authorization"] = "Bearer test"
        imported = client.post(
            "/api/v1/dataset-imports", json={"snapshot": snapshot.model_dump(mode="json")}
        ).json()
        listed = client.get("/api/v1/datasets").json()["datasets"][0]
        detail = client.get(f"/api/v1/datasets/{imported['key']}").json()["summary"]
        assert (
            imported["research_capability"] == listed["research_capability"] == detail["research_capability"]
        )
        assert detail["research_capability"]["max_document_chars"] == 10
        assert not detail["research_available"]


@pytest.mark.parametrize("mode", ["fast", "full", None])
def test_saved_research_preserves_execution_mode_for_display(tmp_path, snapshot, mode):
    repository = Repository(tmp_path)
    repository.put(snapshot.model_dump(mode="json"))
    report = {
        "id": "a" * 32,
        "snapshot": {"sha256": snapshot.digest},
        "task": {"as_of": "2026-10-14", "symbols": ["600100"]},
        "profile": "live",
        "status": "failed",
        "error": "test diagnostic",
        "model_provider": "codex",
        "events": [],
    }
    if mode is not None:
        report["mode"] = mode
    repository.save_run("runs", report)
    with TestClient(create_business_app(Settings(root=tmp_path), "test")) as client:
        client.headers["Authorization"] = "Bearer test"
        response = client.get(f"/api/v1/research-runs/{report['id']}/facts")
        assert response.status_code == 200
        result = response.json()
        assert result["mode"] == mode and result["model_provider"] == "codex"
        assert result["model_call_count"] == 0 and result["facts"] == []


def test_explicit_replay_uses_only_covered_past_research(server_factory, snapshot, monkeypatch):
    with server_factory() as config, TestClient(create_business_app(config, "integration-local")) as client:
        client.headers["Authorization"] = "Bearer integration-local"
        key = client.post(
            "/api/v1/dataset-imports", json={"snapshot": snapshot.model_dump(mode="json")}
        ).json()["key"]
        body = {
            "dataset_key": key,
            "symbols": ["600100"],
            "start": "2026-10-15",
            "end": "2026-10-23",
            "params": {"trend_window": 2, "volatility_window": 2},
            "request_key": "fresh-source",
        }
        first = finished(client, client.post("/api/v1/backtests", json=body).json()["id"])
        assert first["status"] == "succeeded", first
        source_id = first["result"]["backtest_id"]
        source = client.get(f"/api/v1/backtests/{source_id}").json()

        def forbidden(*_args, **_kwargs):
            raise AssertionError("replay unexpectedly invoked a new model research")

        service = client.app.state.service
        monkeypatch.setattr(service, "research", forbidden)
        replay = finished(
            client,
            client.post(
                "/api/v1/backtests", json=dict(body, request_key="explicit-replay", research_from=source_id)
            ).json()["id"],
        )
        assert replay["status"] == "succeeded", replay
        result = client.get(f"/api/v1/backtests/{replay['result']['backtest_id']}").json()
        assert result["new_model_calls"] == 0 and result["event_research"] == "frozen_reports"
        assert [(g["pnl_fen"], g["filled_orders"]) for g in result["groups"]] == [
            (g["pnl_fen"], g["filled_orders"]) for g in source["groups"]
        ]
        # 删除早期研究，只留下后来才得到的报告。不能自动借用它或偷偷重跑模型。
        later = max(
            (service.repo.read_run("runs", key) for key in source["research_ids"]),
            key=lambda r: r["task"]["as_of"],
        )
        bad = service.repo.save_run(
            "backtest-runs", {"id": "b" * 32, "dataset_key": key, "research_ids": [later["id"]]}
        )
        refused = finished(
            client,
            client.post(
                "/api/v1/backtests", json=dict(body, request_key="future-only", research_from=bad["id"])
            ).json()["id"],
        )
        assert refused["status"] == "failed" and "未来结论" in refused["error"]
