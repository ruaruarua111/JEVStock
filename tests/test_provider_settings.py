"""Credentials stay local; connection checks exercise the selected provider."""

import json
import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from jevstock.api import create_business_app
from jevstock.config import Settings
from jevstock.deepseek import DeepSeekRunner
from jevstock.models import CodexRunner, Decision, ModelError
from jevstock.openai_api import OpenAIAPIRunner
from jevstock.provider_settings import ProviderSettings, ProviderUpdate
from jevstock.server import create_app

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["answers"],
    "properties": {"answers": {"type": "array", "items": {"type": "boolean"}, "minItems": 1, "maxItems": 1}},
}


def test_live_deepseek_inference_survives_laya_loading_and_failure(tmp_path, monkeypatch):
    entered, release = threading.Event(), threading.Event()

    def load_laya(progress):
        progress("loading_checkpoint")
        entered.set()
        assert release.wait(5)
        raise ModelError("本地 Laya 权重尚未下载")

    def flash_response(_request):
        event = {"choices": [{"delta": {"content": '{"answers":[true]}'}, "finish_reason": "stop"}]}
        return httpx.Response(200, text=f"data: {json.dumps(event)}\n\ndata: [DONE]\n\n")

    class MockFlash(DeepSeekRunner):
        def __init__(self, options=None):
            super().__init__(options, transport=httpx.MockTransport(flash_response))

    class NoCodex(CodexRunner):
        def __init__(self):
            self.executable = None
            self.model = "test-codex"
            self.timeout = self.retry_timeout = 60

    monkeypatch.setattr("jevstock.server.ROOT", tmp_path)
    monkeypatch.setattr("jevstock.server.LayaRunner", load_laya)
    monkeypatch.setattr("jevstock.server.DeepSeekRunner", MockFlash)
    monkeypatch.setattr("jevstock.server.CodexRunner", NoCodex)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-flash-key")
    chat_payload = {
        "messages": [{"role": "user", "content": json.dumps({"items": [{"text": "test"}]})}],
        "response_format": {"json_schema": {"schema": SCHEMA}},
    }
    route = "/providers/deepseek/runs/direct-test/v1/chat/completions"
    with TestClient(create_app("live", "local", audit_path=tmp_path / "calls.jsonl")) as client:
        client.headers["Authorization"] = "Bearer local"
        try:
            assert entered.wait(2)
            health = client.get("/health").json()
            assert health["laya"]["stage"] == "loading_checkpoint"
            assert health["providers"]["deepseek"]["available"]
            assert client.post("/providers/deepseek/probe", json={}).json()["passed"]
            assert client.post(route, json=chat_payload).status_code == 200
        finally:
            release.set()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            laya = client.get("/health").json()["laya"]
            if laya["stage"] == "failed":
                break
            time.sleep(0.01)
        assert laya["stage"] == "failed" and not laya["available"]
        fast = client.post("/v1/systemone", json={"state": "test", "questions": {"q": {"type": "noul"}}})
        assert fast.status_code == 503 and "权重尚未下载" in fast.json()["detail"]
        answer = client.post(route, json=chat_payload)
        assert answer.status_code == 200
        assert json.loads(answer.json()["choices"][0]["message"]["content"]) == {"answers": [True]}


def test_encrypted_round_trip_masking_blank_preserve_and_tamper(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    store = ProviderSettings(tmp_path)
    secret = "sk-private-only-in-test"
    public = store.save("deepseek", ProviderUpdate(model="deepseek-flash", api_key=SecretStr(secret)))
    assert secret not in json.dumps(public)
    assert secret.encode() not in store.path.read_bytes()
    assert public["providers"]["deepseek"]["key_mask"] == "••••••••"
    store.save("deepseek", ProviderUpdate(model="deepseek-flash", timeout_seconds=25))
    assert ProviderSettings(tmp_path).options("deepseek")["api_key"] == secret
    store.save("codex", ProviderUpdate(mode="login", model="test-model"))
    assert store.public()["providers"]["codex"]["mode"] == "login"
    store.path.write_bytes(b"not valid ciphertext")
    with pytest.raises(ValueError, match="无法解密"):
        store.options("deepseek")


def test_migrate_legacy_only_after_readback_and_environment_precedence(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    store = ProviderSettings(tmp_path)
    store.legacy.parent.mkdir(parents=True)
    store.legacy.write_text(
        '[deepseek]\napi_key="legacy-private-key"\nmodel="deepseek-flash"\ntimeout_seconds=60\n'
    )
    assert store.migrate_legacy()
    assert "legacy-private-key" not in store.legacy.read_text()
    assert store.options("deepseek")["api_key"] == "legacy-private-key"
    monkeypatch.setenv("DEEPSEEK_API_KEY", "environment-test-key")
    assert store.options("deepseek")["api_key"] == "environment-test-key"
    assert store.public()["providers"]["deepseek"]["key_source"] == "environment"
    assert not store.migrate_legacy()


def test_credential_api_does_not_echo_inputs_or_secret_in_validation_errors(tmp_path):
    with TestClient(create_business_app(Settings(root=tmp_path), "local")) as client:
        url = "/api/v1/model-settings/deepseek"
        assert client.get("/api/v1/model-settings").status_code == 401
        client.headers["Authorization"] = "Bearer local"
        payload = {"model": "deepseek-flash", "api_key": "test-api-key"}
        assert client.post(url, json=payload).status_code == 200
        assert "test-api-key" not in client.get("/api/v1/model-settings").text
        invalid = client.post(url, json={**payload, "unrecognized": "test-api-key"})
        assert invalid.status_code == 422 and "test-api-key" not in invalid.text
        assert client.post(url, json={"model": "deepseek-flash", "api_key": "has space"}).status_code == 400


def test_official_api_uses_structured_response_without_cli_or_tools():
    def source(request):
        body = json.loads(request.content)
        assert str(request.url) == "https://api.openai.com/v1/responses"
        assert body["text"]["format"]["schema"] == SCHEMA and body["store"] is False
        assert body["reasoning"]["effort"] == "low" and "tools" not in body
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "model": "api-test",
                "output": [
                    {"type": "message", "content": [{"type": "output_text", "text": '{"answers":[true]}'}]}
                ],
                "usage": {"input_tokens": 5, "output_tokens": 2},
            },
        )

    runner = OpenAIAPIRunner({"api_key": "test-key", "model": "api-test"}, httpx.MockTransport(source))
    answer = runner.decide([{"role": "user", "content": "test"}], SCHEMA)
    assert answer.value == {"answers": [True]} and answer.usage["input_tokens"] == 5


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(401, text="private-test-key"),
        httpx.Response(200, json={"status": "incomplete"}),
        httpx.Response(
            200,
            json={"status": "completed", "output": [{"type": "message", "content": [{"type": "refusal"}]}]},
        ),
        httpx.Response(200, json={"status": "completed", "output": [{"type": "function_call"}]}),
        httpx.Response(
            200,
            json={
                "status": "completed",
                "output": [
                    {"type": "message", "content": [{"type": "output_text", "text": '{"answers":[1]}'}]}
                ],
            },
        ),
    ],
)
def test_api_invalid_outputs_fail_without_secret_or_false(response):
    runner = OpenAIAPIRunner(
        {"api_key": "private-test-key", "model": "api-test"}, httpx.MockTransport(lambda _: response)
    )
    with pytest.raises(ModelError) as error:
        runner.decide([], SCHEMA)
    assert "private-test-key" not in str(error.value)


def test_probe_sends_one_bounded_request_and_tracks_run(tmp_path):
    class Runner(CodexRunner):
        def __init__(self):
            self.calls = []

        timeout = 240
        retry_timeout = 45
        effort = "high"
        available = True
        model = "probe-test"

        def decide(self, messages, schema, **_):
            self.calls.append((self.timeout, self.effort, messages))
            return Decision({"answers": [True]}, {}, self.model, 10)

    runner = Runner()
    with TestClient(
        create_app("fixture", "local", slow=runner, audit_path=tmp_path / "calls.jsonl")
    ) as client:
        assert client.post("/providers/codex/probe", json={}).status_code == 401
        result = client.post(
            "/providers/codex/probe", json={"run_id": "test-probe"}, headers={"Authorization": "Bearer local"}
        )
        assert result.status_code == 200 and result.json()["passed"]
    assert len(runner.calls) == 1 and runner.calls[0][:2] == (30, "low")


def test_model_test_job_saves_provider_revision_and_real_result(tmp_path, monkeypatch):
    calls = []

    def source(url, **kwargs):
        calls.append(url)
        return httpx.Response(200, json={"passed": True, "model": "test-flash", "elapsed_ms": 12})

    monkeypatch.setattr("jevstock.api.httpx.post", source)
    with TestClient(create_business_app(Settings(root=tmp_path), "local")) as client:
        client.headers["Authorization"] = "Bearer local"
        row = client.post("/api/v1/model-tests/deepseek", json={}).json()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            job = client.get(f"/api/v1/jobs/{row['id']}").json()
            if job["status"] in {"succeeded", "failed"}:
                break
            time.sleep(0.02)
        assert job["status"] == "succeeded" and job["result"]["passed"]
        metadata = client.get("/api/v1/jobs").json()["jobs"][0]
        assert metadata["provider"] == "deepseek" and metadata["settings_revision"] == "legacy"
    assert len(calls) == 1 and calls[0].endswith("/providers/deepseek/probe")
