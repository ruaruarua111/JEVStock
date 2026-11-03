"""One bounded real Codex CLI classification; uses existing official CLI login."""

import json
from pathlib import Path

from jevstock.models import CodexRunner, checked_answers

schema = {
    "type": "object",
    "properties": {"answers": {"type": "array", "items": {"type": "boolean"}, "minItems": 3, "maxItems": 3}},
    "required": ["answers"],
    "additionalProperties": False,
}
payload = {
    "condition": "公告明确表示本次回购已完成，而非尚未完成或终止",
    "items": [
        {"id": "p0", "text": "截至公告日，本次股份回购计划已实施完毕。"},
        {"id": "p1", "text": "本次回购尚未完成，将继续实施。"},
        {"id": "p2", "text": "董事会决定终止本次回购计划，此前未发生回购成交。"},
    ],
}
runner = CodexRunner()
answer = runner.decide([{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}], schema)
checked_answers(answer.value, schema, 3)
report = {
    "test": "real Codex CLI typed classification",
    "expected": [True, False, False],
    "actual": answer.value["answers"],
    "passed": answer.value["answers"] == [True, False, False],
    "model": answer.model,
    "usage": answer.usage,
    "elapsed_ms": answer.elapsed_ms,
}
Path("runtime/codex-smoke.json").write_text(
    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
)
print(json.dumps(report, ensure_ascii=False, indent=2))
raise SystemExit(0 if report["passed"] else 1)
