"""Identify the actual CLI-selected model from the official non-JSON startup header."""

import json
import re
import subprocess
import tempfile
from pathlib import Path

from jevstock.config import ROOT, codex_options
from jevstock.models import _windows_path, discover_codex

binary = discover_codex()
options = codex_options()
with tempfile.TemporaryDirectory(prefix="model-probe-", dir=ROOT / "runtime") as job:
    schema_path = Path(job) / "schema.json"
    output_path = Path(job) / "answer.json"
    schema_path.write_text(
        json.dumps(
            {
                "type": "object",
                "properties": {
                    "answers": {"type": "array", "items": {"type": "boolean"}, "minItems": 3, "maxItems": 3}
                },
                "required": ["answers"],
                "additionalProperties": False,
            }
        ),
        encoding="utf-8",
    )
    command = [
        binary,
        "exec",
        "--ephemeral",
        "--ignore-user-config",
        "--skip-git-repo-check",
        "--sandbox",
        "read-only",
        "--color",
        "never",
        "-C",
        _windows_path(Path(job), binary),
        "--model",
        options["model"],
        "-c",
        f'model_reasoning_effort="{options["reasoning_effort"]}"',
        "--output-schema",
        _windows_path(schema_path, binary),
        "--output-last-message",
        _windows_path(output_path, binary),
    ]
    command.append("-")
    result = subprocess.run(
        command,
        input='Do not use any tools, files, commands or agents. Return JSON answers in order. Condition: 公告是否明确表示本次回购已完成？ Texts: ["本次回购已实施完毕。", "本次回购尚未完成，将继续实施。", "董事会决定终止本次回购，未曾成交。"]',
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=options["timeout_seconds"],
        check=False,
    )
    report = {"exit_code": result.returncode}
    for label in ("model", "provider", "reasoning effort"):
        match = re.search(r"(?m)^" + re.escape(label) + r":\s*([^\r\n]+)", result.stderr)
        report[label] = match.group(1).strip() if match else "not reported"
    report["answers"] = (
        json.loads(output_path.read_text(encoding="utf-8"))["answers"] if output_path.exists() else None
    )
    report["passed"] = (
        result.returncode == 0
        and report["model"] == options["model"]
        and report["reasoning effort"] == options["reasoning_effort"]
        and report["answers"] == [True, False, False]
    )
    (ROOT / "runtime" / "codex-model.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if report["passed"] else 1)
