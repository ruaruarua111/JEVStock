"""Automatic verification has one accepted answer and an attributable attempt trail."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from jevstock.deepseek import DeepSeekRunner
from jevstock.models import Decision, FixtureRunner, ModelError
from jevstock.openai_api import OpenAIAPIRunner
from jevstock.provider_settings import AgentPoolUpdate, ProviderSettings
from jevstock.server import create_app

SCHEMA = {
    "type": "object",
    "required": ["answers"],
    "additionalProperties": False,
    "properties": {"answers": {"type": "array", "items": {"type": "boolean"}, "minItems": 1, "maxItems": 1}},
}


def body(answer_item=None):
    return {
        "messages": [
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "condition": "Does the update belong to this plan?",
                        "items": [answer_item or {"left": {"doc_id": "p1"}, "right": {"doc_id": "u1"}}],
                    }
                ),
            }
        ],
        "response_format": {"json_schema": {"schema": SCHEMA}},
    }


class Scripted:
    timeout = 10
    available = True

    def __init__(self, model, *outcomes):
        self.model, self.effort = model, "max" if "astra" in model else "disabled"
        self.outcomes = list(outcomes)
        self.calls = []

    def decide(self, messages, schema, progress=None, cancelled=None):
        self.calls.append({"model": self.model, "effort": self.effort, "timeout": self.timeout})
        value = self.outcomes.pop(0) if self.outcomes else True
        if callable(value):
            value = value()
        if isinstance(value, Exception):
            raise value
        return Decision({"answers": [value]}, {"input_tokens": 5, "output_tokens": 1}, self.model, 1)


def client_for(tmp_path, first, second, store=None):
    return TestClient(
        create_app(
            token="local",
            audit_path=tmp_path / "calls.jsonl",
            provider_settings=store,
            agent_runners={"deepseek": first, "gpt_astra": second},
        ),
        headers={"Authorization": "Bearer local"},
    )


def complete(client, run="r1", payload=None):
    return client.post(f"/providers/auto/runs/{run}/v1/chat/completions", json=payload or body())


def test_resource_failure_switches_once_and_pins_the_backup(tmp_path):
    first = Scripted("deepseek-test", ModelError("service unavailable", code="upstream"))
    second = Scripted("gpt-6-astra", False, True)
    with client_for(tmp_path, first, second) as client:
        route = client.post("/runs/r1/routing", json={}).json()
        assert route["timeout_seconds"] == 50 and route["selected_agent"] == "deepseek"
        response = complete(client)
        assert response.status_code == 200, response.text
        assert json.loads(response.json()["choices"][0]["message"]["content"])["answers"] == [False]
        assert complete(client).status_code == 200
        state = client.get("/runs/r1/status").json()
        audit = client.get("/runs/r1/audit").json()
    assert len(first.calls) == 1 and len(second.calls) == 2
    assert state["agent_route"]["selected_agent"] == "gpt_astra"
    assert state["agent_completed"] == {"gpt_astra": 2}
    assert state["agent_route"]["attempt_count"] == 3
    assert state["agent_route"]["transitions"][0]["reason_code"] == "upstream"
    assert [row["accepted"] for row in audit] == [False, True, True]
    assert audit[0]["logical_call_id"] == audit[1]["logical_call_id"] != audit[2]["logical_call_id"]
    assert audit[1]["item_ids"] == [{"plan_id": "p1", "update_id": "u1"}]
    assert audit[1]["route_sha256"] == route["configuration_sha256"]
    assert audit[1]["reasoning_effort"] == "max"
    assert "answers" not in state["agent_route"]["attempts"][1]


@pytest.mark.parametrize("code", ["contract", "cancelled", "refusal", "tool", "input", "truncated"])
def test_non_resource_failure_never_asks_another_agent(tmp_path, code):
    first, second = Scripted("deepseek-test", ModelError("bounded failure", code=code)), Scripted("astra")
    with client_for(tmp_path, first, second) as client:
        assert complete(client).status_code == 422
        assert client.get("/runs/r1/audit").json()[0]["error_code"] == code
    assert len(first.calls) == 1 and second.calls == []


def test_false_is_a_success_and_invalid_answer_is_not_fallback(tmp_path):
    first, second = Scripted("deepseek-test", False, "false"), Scripted("astra")
    with client_for(tmp_path, first, second) as client:
        assert complete(client).status_code == 200
        assert complete(client).status_code == 422
    assert len(first.calls) == 2 and second.calls == []


def test_missing_primary_is_skipped_and_empty_pool_is_unavailable(tmp_path):
    first, second = Scripted("missing"), Scripted("astra")
    first.available = False
    with client_for(tmp_path, first, second) as client:
        health = client.get("/health").json()["providers"]["auto"]
        assert health["available"] and not health["agents"]["deepseek"]["configured"]
        assert complete(client).status_code == 200
    assert not first.calls and len(second.calls) == 1
    second.available = False
    with client_for(tmp_path, first, second) as client:
        assert not client.post("/runs/r1/routing", json={}).json()["available"]
        assert complete(client).status_code == 422
    assert len(second.calls) == 1


def test_cancel_during_primary_stops_without_backup_or_adopting_late_answer(tmp_path):
    first, second = Scripted("deepseek-test"), Scripted("astra")
    with client_for(tmp_path, first, second) as client:

        def cancel():
            assert client.post("/runs/r1/cancel").status_code == 200
            return True

        first.outcomes.append(cancel)
        assert complete(client).status_code == 422
        audit = client.get("/runs/r1/audit").json()
        assert not audit[0]["accepted"] and audit[0]["error_code"] == "cancelled"
    assert not second.calls


def test_pool_priority_and_snapshot_survive_configuration_changes(tmp_path):
    store = ProviderSettings(tmp_path)
    first, second = Scripted("deepseek-test"), Scripted("astra")
    with client_for(tmp_path, first, second, store) as client:
        frozen = client.post("/runs/r1/routing", json={}).json()["configuration"]
        store.save_pool(AgentPoolUpdate(priority=["gpt_astra"]))
        assert complete(client).status_code == 200
        assert client.post("/runs/r2/routing", json={"snapshot": frozen}).status_code == 200
        assert complete(client, "r2").status_code == 200
        assert complete(client, "r3").status_code == 200
        assert client.post("/runs/r4/routing", json={"snapshot": {"tampered": True}}).status_code == 409
    assert len(first.calls) == 2 and len(second.calls) == 1


@pytest.mark.parametrize("provider,agent", [("deepseek", "deepseek"), ("codex", "gpt_astra")])
def test_rotated_legacy_key_is_used_by_new_runs_but_not_frozen_snapshots(
    tmp_path, monkeypatch, provider, agent
):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    store = ProviderSettings(tmp_path)
    store.save_pool(AgentPoolUpdate(priority=[agent]))
    sent = []

    def rotate(key):
        store.legacy.write_text(
            f'[{provider}]\nmode="api"\nmodel="review-model"\ntimeout_seconds=10\napi_key="{key}"\n',
            encoding="utf-8",
        )

    def respond(request):
        sent.append(request.headers["authorization"])
        if request.url.path.endswith("/responses"):
            return httpx.Response(
                200,
                json={
                    "status": "completed",
                    "model": "gpt-6-astra",
                    "output": [
                        {
                            "type": "message",
                            "content": [{"type": "output_text", "text": '{"answers":[true]}'}],
                        }
                    ],
                },
            )
        event = {
            "model": "review-model",
            "choices": [{"delta": {"content": '{"answers":[true]}'}, "finish_reason": "stop"}],
        }
        return httpx.Response(200, text="data: " + json.dumps(event) + "\n\ndata: [DONE]\n\n")

    class LocalDeepSeek(DeepSeekRunner):
        def __init__(self, options=None):
            super().__init__(
                store.options("deepseek") if options is None else options, httpx.MockTransport(respond)
            )

    class LocalOpenAI(OpenAIAPIRunner):
        def __init__(self, options):
            super().__init__(options, httpx.MockTransport(respond))

    class NoCLI(FixtureRunner):
        executable, model, effort, timeout, retry_timeout = None, "fixture", "low", 10, 10

    monkeypatch.setattr("jevstock.server.DeepSeekRunner", LocalDeepSeek)
    monkeypatch.setattr("jevstock.server.OpenAIAPIRunner", LocalOpenAI)
    monkeypatch.setattr("jevstock.server.CodexRunner", NoCLI)
    rotate("review-old-key")

    def app():
        return create_app(
            profile="live",
            token="local",
            fast=FixtureRunner(),
            audit_path=tmp_path / "calls.jsonl",
            provider_settings=store,
        )

    with TestClient(app(), headers={"Authorization": "Bearer local"}) as client:
        original = client.post("/runs/original/routing", json={}).json()
        assert complete(client, "original").status_code == 200
        assert sent[-1] == "Bearer review-old-key"
        rotate("review-new-key")
        assert (
            client.post(f"/providers/{provider}/runs/explicit/v1/chat/completions", json=body()).status_code
            == 200
        )
        assert sent[-1] == "Bearer review-new-key"
        replacement = client.post("/runs/replacement/routing", json={}).json()
        assert complete(client, "replacement").status_code == 200
        assert sent[-1] == "Bearer review-new-key"
        assert replacement["configuration_sha256"] != original["configuration_sha256"]
        assert complete(client, "original").status_code == 200
        assert sent[-1] == "Bearer review-old-key"
        assert (
            client.post("/runs/child/routing", json={"snapshot": original["configuration"]}).status_code
            == 200
        )
        assert complete(client, "child").status_code == 200
        assert sent[-1] == "Bearer review-old-key"
        public = json.dumps(
            [
                original,
                replacement,
                client.get("/runs/replacement/status").json(),
                client.get("/runs/replacement/audit").json(),
            ]
        )
        assert "review-old-key" not in public and "review-new-key" not in public

    # A restarted service cannot reconstruct the old credential from a public snapshot.
    with TestClient(app(), headers={"Authorization": "Bearer local"}) as restarted:
        response = restarted.post("/runs/restored/routing", json={"snapshot": original["configuration"]})
        assert response.status_code == 409
        assert complete(restarted, "fresh-after-restart").status_code == 200
        assert sent[-1] == "Bearer review-new-key"
        assert restarted.post("/runs/original/routing", json={}).status_code == 200
        assert (
            restarted.post("/runs/original/routing", json={"snapshot": original["configuration"]}).status_code
            == 409
        )


def test_disabled_fallback_and_all_candidates_failed_are_finite(tmp_path):
    store = ProviderSettings(tmp_path)
    store.save_pool(AgentPoolUpdate(fallback_on_unavailable=False))
    first = Scripted("deepseek-test", ModelError("offline", code="transport"))
    second = Scripted("astra")
    with client_for(tmp_path, first, second, store) as client:
        assert complete(client).status_code == 422
        assert complete(client).status_code == 422
    assert len(first.calls) == 1 and not second.calls
    store.save_pool(AgentPoolUpdate())
    first.outcomes.append(ModelError("offline", code="transport"))
    second.outcomes.append(ModelError("login expired", code="auth"))
    with client_for(tmp_path, first, second, store) as client:
        assert complete(client).status_code == 422
        assert len(client.get("/runs/r1/audit").json()) == 3  # prior failed attempt is retained


def test_local_busy_and_explicit_provider_do_not_enter_auto_fallback(tmp_path):
    started, release = threading.Event(), threading.Event()

    def block():
        started.set()
        assert release.wait(10)
        return True

    first, second = Scripted("deepseek-test", block), Scripted("astra")
    with client_for(tmp_path, first, second) as client, ThreadPoolExecutor() as executor:
        pending = executor.submit(complete, client)
        assert started.wait(10)
        try:
            assert complete(client, "busy").status_code == 429
        finally:
            release.set()
        assert pending.result().status_code == 200
        # Legacy explicit DeepSeek remains unconfigured in fixture mode.
        assert (
            client.post("/providers/deepseek/runs/explicit/v1/chat/completions", json=body()).status_code
            == 422
        )
    assert len(first.calls) == 1 and not second.calls


def test_astra_probe_preserves_max_and_reports_its_revision(tmp_path):
    first, second = Scripted("deepseek-test"), Scripted("gpt-6-astra")
    with client_for(tmp_path, first, second) as client:
        response = client.post("/providers/gpt_astra/probe", json={"run_id": "probe"})
        assert response.status_code == 200, response.text
        assert response.json()["reasoning_effort"] == "max"
        assert client.get("/health").json()["providers"]["auto"]["last_test"]["gpt_astra"]["passed"]
    assert second.calls[0]["effort"] == "max"


@pytest.mark.parametrize("run_id", [[], {}, 42, None, "", " ", "x" * 151])
def test_probe_rejects_invalid_run_id_without_occupying_model_gate(tmp_path, run_id):
    first, second = Scripted("deepseek-test"), Scripted("astra")
    with client_for(tmp_path, first, second) as client:
        invalid = client.post("/providers/gpt_astra/probe", json={"run_id": run_id})
        assert invalid.status_code == 422
        assert second.calls == []
        assert complete(client).status_code == 200


@pytest.mark.parametrize(
    "endpoint",
    ["/providers/gpt_astra/probe", "/reviews/entries", "/providers/auto/runs/r1/v1/chat/completions"],
)
def test_audit_write_failure_clears_activity_and_releases_shared_gate(tmp_path, monkeypatch, endpoint):
    class ReviewRunner(Scripted):
        def __init__(self, *args, **kwargs):
            super().__init__("deepseek-test")

        def decide(self, messages, schema, **kwargs):
            if "reviews" in schema["properties"]:
                return Decision(
                    {
                        "reviews": [
                            {
                                "symbol": "600100",
                                "allow_entry": False,
                                "reason": "Needs review",
                                "evidence_ids": [],
                            }
                        ]
                    },
                    {},
                    self.model,
                    1,
                )
            return super().decide(messages, schema, **kwargs)

    monkeypatch.setattr("jevstock.server.DeepSeekRunner", ReviewRunner)
    audit_path = tmp_path / "calls.jsonl"
    original_open = Path.open
    failures = []

    def open_file(path, mode="r", *args, **kwargs):
        if path == audit_path and mode == "a" and not failures:
            failures.append(True)
            raise OSError("simulated full audit storage")
        return original_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_file)
    app = create_app(
        profile="live",
        token="local",
        fast=FixtureRunner(),
        slow=FixtureRunner(),
        audit_path=audit_path,
        provider_settings=ProviderSettings(tmp_path),
        agent_runners={"deepseek": ReviewRunner(), "gpt_astra": Scripted("astra")},
    )
    payload = (
        body() if endpoint.endswith("completions") else {"run_id": "r1", "items": [{"symbol": "600100"}]}
    )
    with TestClient(app, headers={"Authorization": "Bearer local"}, raise_server_exceptions=False) as client:
        response = client.post(endpoint, json=payload)
        assert response.status_code in {422, 500} and failures
        status = client.get("/runs/r1/status").json()
        assert status["current"] is None and status["last_success"] is False
        if endpoint.endswith("completions"):
            attempt = status["agent_route"]["attempts"][0]
            assert attempt["accepted"] is False and attempt["error_code"] == "audit"
        if endpoint.endswith("probe"):
            assert not client.get("/health").json()["providers"]["auto"]["last_test"]["gpt_astra"]["passed"]
        assert complete(client, "after-failure").status_code == 200
