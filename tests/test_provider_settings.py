"""Credentials stay local; connection checks exercise the selected provider."""

import asyncio
import errno
import json
import subprocess
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from jevstock.api import create_business_app
from jevstock.config import Settings
from jevstock.deepseek import DeepSeekRunner
from jevstock.models import CodexRunner, Decision, ModelError
from jevstock.openai_api import OpenAIAPIRunner
from jevstock.provider_settings import AgentPoolUpdate, ProviderSettings, ProviderUpdate
from jevstock.server import create_app

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["answers"],
    "properties": {"answers": {"type": "array", "items": {"type": "boolean"}, "minItems": 1, "maxItems": 1}},
}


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
        assert body["max_output_tokens"] == 2048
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
    "response,code",
    [
        (httpx.Response(401, text="private-test-key"), "auth"),
        (httpx.Response(200, json={"status": "incomplete"}), "truncated"),
        (
            httpx.Response(
                200,
                json={
                    "status": "completed",
                    "output": [{"type": "message", "content": [{"type": "refusal"}]}],
                },
            ),
            "refusal",
        ),
        (httpx.Response(200, json={"status": "completed", "output": [{"type": "function_call"}]}), "tool"),
        (
            httpx.Response(
                200,
                json={
                    "status": "completed",
                    "output": [
                        {"type": "message", "content": [{"type": "output_text", "text": '{"answers":[1]}'}]}
                    ],
                },
            ),
            "contract",
        ),
    ],
)
def test_api_invalid_outputs_fail_without_secret_or_false(response, code):
    runner = OpenAIAPIRunner(
        {"api_key": "private-test-key", "model": "api-test"}, httpx.MockTransport(lambda _: response)
    )
    with pytest.raises(ModelError) as error:
        runner.decide([], SCHEMA)
    assert "private-test-key" not in str(error.value)
    assert error.value.code == code and error.value.fallback_allowed == (code == "auth")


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


def test_agent_pool_defaults_and_round_trip_preserve_connection_credentials(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    store = ProviderSettings(tmp_path)
    default = store.pool()
    assert default == {**AgentPoolUpdate().model_dump(), "revision": default["revision"]}
    assert len(default["revision"]) == 64 and store.pool() == default
    connection = store.save(
        "codex", ProviderUpdate(model="connection-model", api_key=SecretStr("test-private-key"))
    )["providers"]["codex"]
    connected = store.pool()
    assert connected["revision"] != default["revision"]
    selected = store.save_pool(AgentPoolUpdate(priority=["gpt_astra"], fallback_on_unavailable=False))
    assert selected["revision"] != connected["revision"]
    assert selected["gpt_astra"] == {"model": "gpt-6-astra", "reasoning_effort": "max"}
    assert ProviderSettings(tmp_path).pool() == selected
    assert store.public()["providers"]["codex"] == connection
    assert store.options("codex")["api_key"] == "test-private-key"
    assert "test-private-key" not in json.dumps(store.public())
    assert b"test-private-key" not in store.path.read_bytes()
    assert store.save_pool(AgentPoolUpdate(priority=[]))["priority"] == []


def test_agent_pool_revision_tracks_connection_updates_and_nonsecret_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("JEVSTOCK_CODEX_EFFORT", "low")
    store = ProviderSettings(tmp_path)
    initial = store.save_pool(AgentPoolUpdate(priority=["gpt_astra", "deepseek"]))
    store.save("codex", ProviderUpdate(mode="login", model="new-login-model"))
    configured = store.pool()
    assert initial["revision"] != configured["revision"]
    assert initial["priority"] == configured["priority"] == ["gpt_astra", "deepseek"]
    monkeypatch.setenv("JEVSTOCK_CODEX_EFFORT", "max")
    assert store.pool()["revision"] != configured["revision"]


@pytest.mark.parametrize(
    "update",
    [
        {"priority": ["deepseek", "deepseek"]},
        {"priority": ["unknown"]},
        {"gpt_astra": {"reasoning_effort": "unsupported"}},
        {"gpt_astra": {"api_key": "not-a-role-setting"}},
    ],
)
def test_agent_pool_rejects_ambiguous_roles_or_connection_fields(update):
    with pytest.raises(ValidationError):
        AgentPoolUpdate.model_validate(update)


@pytest.mark.parametrize("adapter", [DeepSeekRunner, OpenAIAPIRunner])
@pytest.mark.parametrize(
    "status,code,allowed",
    [
        (401, "auth", True),
        (403, "auth", True),
        (402, "unavailable", True),
        (404, "unavailable", True),
        (408, "timeout", True),
        (429, "rate_limit", True),
        (500, "upstream", True),
        (503, "upstream", True),
        (400, "input", False),
    ],
)
def test_api_http_errors_are_typed_sanitized_and_sent_once(adapter, status, code, allowed):
    calls = []

    def source(request):
        calls.append(request)
        return httpx.Response(status, text="private-provider-diagnostic")

    model = adapter({"api_key": "test-key", "model": "test"}, httpx.MockTransport(source))
    with pytest.raises(ModelError) as error:
        model.decide([], SCHEMA)
    assert error.value.code == code and error.value.fallback_allowed is allowed
    assert "private-provider-diagnostic" not in str(error.value) and len(calls) == 1


@pytest.mark.parametrize("adapter", [DeepSeekRunner, OpenAIAPIRunner])
@pytest.mark.parametrize(
    "exception,code", [(httpx.ReadTimeout, "timeout"), (httpx.ConnectError, "transport")]
)
def test_api_transport_failures_are_eligible_for_fallback(adapter, exception, code):
    def source(request):
        raise exception("private-provider-diagnostic", request=request)

    model = adapter({"api_key": "test-key", "model": "test"}, httpx.MockTransport(source))
    with pytest.raises(ModelError) as error:
        model.decide([], SCHEMA)
    assert error.value.code == code and error.value.fallback_allowed
    assert "private-provider-diagnostic" not in str(error.value)


@pytest.mark.parametrize("adapter", [DeepSeekRunner, OpenAIAPIRunner])
@pytest.mark.parametrize(
    "upstream_code,code,allowed", [("server_error", "upstream", True), ("unknown", "contract", False)]
)
def test_api_error_envelopes_do_not_become_negative_answers(adapter, upstream_code, code, allowed):
    body = {"error": {"code": upstream_code, "message": "private-provider-diagnostic"}}
    response = (
        httpx.Response(200, text="data: " + json.dumps(body) + "\n\n")
        if adapter is DeepSeekRunner
        else httpx.Response(200, json={"status": "failed", **body})
    )
    model = adapter({"api_key": "test-key", "model": "test"}, httpx.MockTransport(lambda _: response))
    with pytest.raises(ModelError) as error:
        model.decide([], SCHEMA)
    assert error.value.code == code and error.value.fallback_allowed is allowed
    assert "private-provider-diagnostic" not in str(error.value)


def successful_response(adapter):
    if adapter is DeepSeekRunner:
        return httpx.Response(
            200,
            text='data: {"choices":[{"delta":{"content":"{\\"answers\\":[true]}"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n',
        )
    return httpx.Response(
        200,
        json={
            "status": "completed",
            "output": [
                {"type": "message", "content": [{"type": "output_text", "text": '{"answers":[true]}'}]}
            ],
        },
    )


@pytest.mark.parametrize("adapter", [DeepSeekRunner, OpenAIAPIRunner])
def test_api_cancellation_prevents_dispatch_and_rejects_a_racing_response(adapter):
    calls, cancelled = [], True

    def source(request):
        nonlocal cancelled
        calls.append(request)
        cancelled = True
        return successful_response(adapter)

    model = adapter({"api_key": "test-key", "model": "test"}, httpx.MockTransport(source))
    with pytest.raises(ModelError) as error:
        model.decide([], SCHEMA, cancelled=lambda: cancelled)
    assert error.value.code == "cancelled" and not error.value.fallback_allowed and not calls
    cancelled = False
    with pytest.raises(ModelError) as error:
        model.decide([], SCHEMA, cancelled=lambda: cancelled)
    assert error.value.code == "cancelled" and not error.value.fallback_allowed and len(calls) == 1


@pytest.mark.parametrize("adapter", [DeepSeekRunner, OpenAIAPIRunner])
def test_api_rejects_response_after_total_deadline(adapter):
    async def source(request):
        await asyncio.sleep(0.03)
        return successful_response(adapter)

    model = adapter({"api_key": "test-key", "model": "test"}, httpx.MockTransport(source))
    model.timeout = 0.01
    with pytest.raises(ModelError) as error:
        model.decide([], SCHEMA)
    assert error.value.code == "timeout" and error.value.fallback_allowed


@pytest.mark.parametrize("effort", ["max", "xhigh"])
def test_astra_api_preserves_max_effort_and_uses_full_read_budget(effort):
    def source(request):
        body = json.loads(request.content)
        assert body["model"] == "gpt-6-astra" and body["reasoning"]["effort"] == effort
        assert body["max_output_tokens"] == 8192
        assert request.extensions["timeout"]["read"] == 240
        return successful_response(OpenAIAPIRunner)

    model = OpenAIAPIRunner(
        {"api_key": "test-key", "model": "gpt-6-astra", "reasoning_effort": effort, "timeout_seconds": 240},
        httpx.MockTransport(source),
    )
    assert model.decide([], SCHEMA).value == {"answers": [True]}


@pytest.mark.parametrize(
    "event,code,allowed",
    [
        ({"type": "turn.failed", "error": {"code": "invalid_api_key"}}, "auth", True),
        ({"type": "error", "message": "unexpected status 503 Service Unavailable"}, "upstream", True),
        ({"type": "error", "message": "Not logged in"}, "auth", True),
        ({"type": "turn.failed", "error": {"code": "unknown_error"}}, "contract", False),
        ({"type": "turn.failed", "error": {"code": []}}, "contract", False),
        (
            {"type": "item.completed", "item": {"type": "agent_message", "text": "HTTP 401"}},
            "contract",
            False,
        ),
        ({"type": "item.completed", "item": {"type": "command_execution"}}, "tool", False),
    ],
)
def test_cli_only_falls_back_on_explicit_service_errors(tmp_path, monkeypatch, event, code, allowed):
    class Process:
        returncode = 1

        def communicate(self, *args, **kwargs):
            return json.dumps(event), "private-provider-diagnostic"

    monkeypatch.setattr("jevstock.models.subprocess.Popen", lambda *args, **kwargs: Process())
    model = CodexRunner(executable="fake-codex-for-test", work_root=tmp_path)
    with pytest.raises(ModelError) as error:
        model.decide([], SCHEMA)
    assert error.value.code == code and error.value.fallback_allowed is allowed
    assert "private-provider-diagnostic" not in str(error.value)


def test_cli_cancelled_response_is_not_accepted(tmp_path, monkeypatch):
    cancelled = False

    class Process:
        returncode = 0

        def communicate(self, *args, **kwargs):
            nonlocal cancelled
            cancelled = True
            return '{"type":"turn.completed"}', ""

    def spawn(command, **kwargs):
        Path(command[command.index("--output-last-message") + 1]).write_text('{"answers":[true]}')
        return Process()

    monkeypatch.setattr("jevstock.models.subprocess.Popen", spawn)
    model = CodexRunner(executable="fake-codex-for-test", work_root=tmp_path)
    with pytest.raises(ModelError) as error:
        model.decide([], SCHEMA, cancelled=lambda: cancelled)
    assert error.value.code == "cancelled" and not error.value.fallback_allowed


def test_cli_tool_attempt_is_stopped_before_it_can_turn_into_retryable_timeout(tmp_path, monkeypatch):
    events = '{"type":"item.started","item":{"type":"command_execution"}}\n'
    stopped = []

    class Process:
        pid = 12345

        def poll(self):
            return None

        def kill(self):
            stopped.append(True)

        def communicate(self, *args, **kwargs):
            if "timeout" in kwargs:
                raise subprocess.TimeoutExpired("fake-codex-for-test", 1, output=events)
            return "", ""

    monkeypatch.setattr("jevstock.models.subprocess.Popen", lambda *args, **kwargs: Process())
    monkeypatch.setattr("jevstock.models.os.killpg", lambda *args: stopped.append(True), raising=False)
    model = CodexRunner(executable="fake-codex-for-test", work_root=tmp_path)
    with pytest.raises(ModelError) as error:
        model.decide([], SCHEMA)
    assert stopped and error.value.code == "tool" and not error.value.fallback_allowed


@pytest.mark.parametrize(
    "number,code",
    [
        (errno.ENOEXEC, "unavailable"),
        (errno.ENOENT, "unavailable"),
        (errno.EACCES, "unavailable"),
        (errno.EIO, "contract"),
    ],
)
def test_cli_launch_errors_only_switch_for_known_unavailable_environment(tmp_path, monkeypatch, number, code):
    def spawn(*args, **kwargs):
        raise OSError(number, "private-launch-details", "/private/executable/path")

    monkeypatch.setattr("jevstock.models.subprocess.Popen", spawn)
    model = CodexRunner(executable="fake-codex-for-test", work_root=tmp_path)
    with pytest.raises(ModelError) as error:
        model.decide([], SCHEMA)
    assert error.value.code == code and error.value.fallback_allowed == (code == "unavailable")
    assert "private-launch-details" not in str(error.value) and "/private/executable/path" not in str(
        error.value
    )
