"""Real JEVDB + local Laya + authenticated Codex, using a tiny authored corpus."""

import argparse
import json
from datetime import date
from pathlib import Path

from jevstock.config import Settings
from jevstock.data import demo_snapshot
from jevstock.research import ResearchEngine, compile_task

parser = argparse.ArgumentParser()
parser.add_argument("--port", type=int, default=8765)
args = parser.parse_args()
config = Settings(
    profile="live", fast_url=f"http://127.0.0.1:{args.port}/v1/", slow_url=f"http://127.0.0.1:{args.port}/v1/"
)
snapshot = demo_snapshot()
task = compile_task("核验 600101 回购完成情况", ["600101"], date(2026, 10, 14), snapshot)
result = ResearchEngine(config).run(snapshot, task, "full")
report = {
    "test": "real native JEVDB + pinned local Laya + official Codex CLI",
    "run_id": result["id"],
    "status": result["status"],
    "error": result.get("error"),
    "service": result.get("service"),
    "events": [
        {k: e[k] for k in ["plan_id", "update_id", "status", "display_label", "evidence_score"]}
        for e in result["events"]
    ],
    "native": [
        {"tool": q["tool"], "stats": q["stats"], "elapsed_ms": q["elapsed_ms"]} for q in result["queries"]
    ],
    "elapsed_ms": result["elapsed_ms"],
    "passed": result["status"] == "completed"
    and len(result["events"]) == 1
    and result["events"][0]["status"] == "已完成",
}
Path("runtime/live-smoke.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
raise SystemExit(0 if report["passed"] else 1)
