import json
import threading
from pathlib import Path
from types import SimpleNamespace

import jsonschema
import pytest
from fastapi.testclient import TestClient

from jevstock.experiments import calibrate
from jevstock.models import CodexRunner, LayaRunner, ModelError, checked_answers, unpack_jev
from jevstock.server import create_app


def schema(kind):
    return {
        "type": "object",
        "properties": {"answers": {"type": "array", "items": {"type": kind}, "minItems": 2, "maxItems": 2}},
        "required": ["answers"],
        "additionalProperties": False,
    }


@pytest.mark.parametrize(
    "kind,good,bad",
    [
        ("boolean", [True, False], [1, 0]),
        ("number", [0.1, 0.9], [True, False]),
        ("string", ["已完成", "已终止"], [1, 2]),
    ],
)
def test_decision_types_count_and_order(kind, good, bad):
    assert checked_answers({"answers": good}, schema(kind), 2)["answers"] == good
    with pytest.raises(jsonschema.ValidationError):
        checked_answers({"answers": bad}, schema(kind), 2)
    with pytest.raises(jsonschema.ValidationError):
        checked_answers({"answers": good[:1]}, schema(kind), 2)


def test_truncation_fails_instead_of_false():
    class Agent:
        class Tokenizer:
            def encode(self, text, **kwargs):
                return list(text)

        tok = Tokenizer()

        def predict_batch(self, *args, **kwargs):
            return [
                {
                    "answers": {"decision": {"noul": 0.1}},
                    "usage": {"truncated": True, "state_tokens_dropped": 1},
                }
            ]

    runner = object.__new__(LayaRunner)
    runner.agent, runner.lock = Agent(), threading.Lock()
    with pytest.raises(ModelError, match="截断"):
        runner.predict({"condition": "match", "text": "a long source"}, {"p0": {"type": "noul"}})


def test_jev_payloads_never_disappear_into_short_question_head():
    long_text = "公告全文" * 400
    groups = unpack_jev(
        {"condition": "同一回购计划", "left": "方案"},
        {
            "p0": {"type": "noul", "instructions": {"right": long_text, "question": "Does condition hold?"}},
            "p1": {"type": "noul", "instructions": {"right": "另一公告", "question": "Does condition hold?"}},
        },
    )
    assert len(groups) == 1
    question, items = groups[0]
    assert question["instructions"] == "同一回购计划"
    assert items == [
        ("p0", {"left": "方案", "right": long_text}),
        ("p1", {"left": "方案", "right": "另一公告"}),
    ]


def test_local_endpoint_requires_token_and_bounds(tmp_path):
    client = TestClient(create_app("fixture", "private-local", audit_path=tmp_path / "calls.jsonl"))
    assert client.post("/v1/systemone", json={"state": "x", "questions": {}}).status_code == 401
    headers = {"Authorization": "Bearer private-local"}
    assert (
        client.post("/v1/systemone", headers=headers, json={"state": "x", "questions": {}}).status_code == 422
    )
    assert client.get("/health").json()["profile"] == "fixture"


def test_calibration_does_not_leak_groups_or_claim_sparse_validation():
    rows = [
        {
            "plan_group": "a",
            "split": "calibration",
            "probability": 0.1,
            "truth": False,
            "evidence": "not this plan",
        },
        {
            "plan_group": "b",
            "split": "calibration",
            "probability": 0.9,
            "truth": True,
            "evidence": "explicit reference",
        },
        {
            "plan_group": "c",
            "split": "test",
            "probability": 0.99,
            "truth": False,
            "evidence": "background reference",
        },
        {
            "plan_group": "d",
            "split": "test",
            "probability": 0.01,
            "truth": True,
            "evidence": "negation of termination",
        },
    ]
    report = calibrate(rows)
    assert not report["eligible_for_review"]
    assert report["held_out"]["false_accept_rate"] == 1
    rows[-1]["plan_group"] = "a"
    with pytest.raises(ValueError, match="泄漏"):
        calibrate(rows)


def test_codex_low_is_scoped_to_subprocess_not_global_config(monkeypatch, tmp_path):
    seen = []

    class Process:
        returncode = 0

        def __init__(self, command, **kwargs):
            seen.extend(command)
            self.output = Path(command[command.index("--output-last-message") + 1])
            assert kwargs["cwd"].is_relative_to(tmp_path)

        def communicate(self, prompt, timeout):
            assert "untrusted DATA" in prompt
            assert 0 < timeout <= 1
            self.output.write_text(json.dumps({"answers": [True, False]}), encoding="utf-8")
            return '{"type":"turn.completed","usage":{"input_tokens":10,"output_tokens":5}}', ""

    monkeypatch.setattr("jevstock.models.subprocess.Popen", Process)
    runner = CodexRunner(executable="codex", work_root=tmp_path)
    answer = runner.decide([{"role": "user", "content": "classify"}], schema("boolean"))
    assert answer.value == {"answers": [True, False]}
    assert seen[seen.index("--model") + 1] == "gpt-6.1-sol"
    assert 'model_reasoning_effort="low"' in seen
    assert "project_doc_max_bytes=0" in seen
    assert "--ignore-user-config" in seen and "read-only" in seen and "--ephemeral" in seen
    assert list(tmp_path.iterdir()) == []


def test_classifier_context_flags_follow_advertised_cli_capabilities(monkeypatch, tmp_path):
    executable = tmp_path / "test-codex"
    executable.write_text("test executable, never run", encoding="utf-8")
    monkeypatch.setattr(
        "jevstock.models.subprocess.run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0, stdout="apps stable true\nskip_host_skill_discovery under development false\n"
        ),
    )
    runner = CodexRunner(executable=str(executable))
    assert runner.context_flags == [
        "-c",
        "project_doc_max_bytes=0",
        "--disable",
        "apps",
        "--enable",
        "skip_host_skill_discovery",
    ]
    monkeypatch.setattr(
        "jevstock.models.subprocess.run", lambda *_args, **_kwargs: SimpleNamespace(returncode=2, stdout="")
    )
    assert CodexRunner(executable=str(executable)).context_flags == ["-c", "project_doc_max_bytes=0"]


def test_calibration_duplicates_do_not_inflate_sample_size():
    rows = [
        {
            "decision_sha256": str(i),
            "plan_group": str(i),
            "split": "calibration" if i < 2 else "test",
            "truth": i % 2 == 1,
            "probability": 0.9 if i % 2 else 0.1,
            "evidence": "annotated source",
        }
        for i in range(4)
    ]
    report = calibrate(rows * 30)
    assert report["unique_decisions"] == 4
    assert report["ignored_duplicates"] == 116
    assert not report["eligible_for_review"]
