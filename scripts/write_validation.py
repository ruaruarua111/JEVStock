"""Export measured acceptance evidence; never manufacture passed checks."""

import json
import xml.etree.ElementTree as ET
from datetime import datetime
from importlib.metadata import version

from jevstock.config import MODEL_REVISION, ROOT, codex_options

runtime = ROOT / "runtime"
suite = ET.parse(runtime / "pytest.xml").getroot().find("testsuite")
if suite is None or int(suite.attrib["failures"]) or int(suite.attrib["errors"]):
    raise SystemExit("Cannot publish acceptance evidence for failed or absent tests")
model = json.loads((runtime / "codex-model.json").read_text(encoding="utf-8"))
live = json.loads((runtime / "live-smoke.json").read_text(encoding="utf-8"))
if not model.get("passed") or not live.get("passed") or live["service"]["slow_reasoning_effort"] != "max":
    raise SystemExit("Real Max inference has not passed")
benchmark_file = max((runtime / "experiments").glob("benchmark-*.json"), key=lambda p: p.stat().st_mtime)
benchmark = json.loads(benchmark_file.read_text(encoding="utf-8"))
probability_file = runtime / "probabilities-demo.jsonl"
observations = [json.loads(line) for line in probability_file.read_text(encoding="utf-8").splitlines()]
report = {
    "recorded_at": datetime.now().astimezone().isoformat(),
    "environment": "WSL Ubuntu-24.04, CPython 3.12, CPU, project-local environment",
    "versions": {
        name: version(name) for name in ["jevdb", "duckdb", "laya", "torch", "transformers", "streamlit"]
    },
    "laya_revision": MODEL_REVISION,
    "project_codex": codex_options(),
    "pytest": suite.attrib,
    "cli_model_verification": model,
    "live_pipeline": live,
    "probability_collection": {
        "items": len(observations),
        "labelled": sum(o["truth"] is not None for o in observations),
        "kind": "synthetic; real Laya inference; awaiting annotation",
    },
    "fixture_benchmark": benchmark,
    "limits": [
        "Synthetic data only in shipped demo; real source ingestion is optional and not asserted to have been verified against live market sources",
        "Laya misclassified the completion example as termination; Boolean slow review corrected the state",
        "No real-corpus accuracy or paper speedup reproduced; model load and inference latency are local observations",
        "Native and ledger tests use an explicit fixture scorer; real model checks are separate",
        "Skills validation and Ruff checks were run separately; they are not inferred from pytest",
    ],
}
path = ROOT / "docs" / "validation.json"
path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({"artifact": str(path), "tests": suite.attrib["tests"], "real_max_pipeline": True}))
