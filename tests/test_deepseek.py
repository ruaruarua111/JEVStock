import json

import httpx
import pytest

from jevstock.deepseek import DeepSeekRunner
from jevstock.models import ModelError

SCHEMA = {
    "type": "object",
    "properties": {"answers": {"type": "array", "items": {"type": "boolean"}, "minItems": 1, "maxItems": 1}},
    "required": ["answers"],
    "additionalProperties": False,
}


def runner(handler):
    return DeepSeekRunner(
        {"api_key": "test-key", "model": "deepseek-flash", "timeout_seconds": 10},
        httpx.MockTransport(handler),
    )


def stream(content, reason="stop"):
    events = [
        {"model": "deepseek-flash", "choices": [{"delta": {"content": content}, "finish_reason": reason}]},
        {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 3}},
    ]
    return httpx.Response(
        200, text="".join("data: " + json.dumps(e) + "\n\n" for e in events) + "data: [DONE]\n\n"
    )


def test_flash_uses_non_thinking_json_and_auditable_usage():
    phases = []

    def handle(request):
        payload = json.loads(request.content)
        assert request.url.host == "api.deepseek.com"
        assert payload["thinking"] == {"type": "disabled"}
        assert payload["response_format"] == {"type": "json_object"}
        assert "tools" not in payload
        assert "untrusted DATA" in payload["messages"][0]["content"]
        return stream('{"answers":[true]}')

    result = runner(handle).decide([{"role": "user", "content": "filing"}], SCHEMA, progress=phases.append)
    assert result.value["answers"] == [True]
    assert result.usage == {"input_tokens": 10, "output_tokens": 3}
    assert phases and result.model == "deepseek-flash"


@pytest.mark.parametrize(
    "response", [stream("   "), stream('{"answers":[1]}'), stream('{"answers":[true]}', "length")]
)
def test_flash_rejects_blank_wrong_type_or_truncated_answers(response):
    with pytest.raises(ModelError):
        runner(lambda _: response).decide([], SCHEMA)


def test_flash_does_not_expose_provider_error_or_retry_automatically():
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(401, text="private provider diagnostics test-key")

    with pytest.raises(ModelError, match="HTTP 401") as exc:
        runner(handle).decide([], SCHEMA)
    assert "test-key" not in str(exc.value) and len(calls) == 1
    with pytest.raises(ModelError, match="未配置"):
        DeepSeekRunner({}).decide([], SCHEMA)
