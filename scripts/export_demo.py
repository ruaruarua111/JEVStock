"""Publish measured demo summaries/screenshots; keep raw documents and ledgers local."""

import argparse
import json
import shutil
from hashlib import sha256
from pathlib import Path

from jevstock.config import ROOT


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, default=ROOT / "runtime/real-demo")
    parser.add_argument("--output", type=Path, default=ROOT / "docs/demo/2026-11-09")
    args = parser.parse_args()
    browser = read(args.input / "browser-final/report.json")
    strategy_browser = read(args.input / "strategy-browser/report.json")
    strategies = read(args.input / "strategy-browser/results.json")
    research = read(args.input / "browser-final/research.json")
    account = read(args.input / "browser-final/account.json")
    checks = read(args.input / "checks-final/checks.json")
    if not all(r.get("passed") for r in [browser, strategy_browser, checks]):
        raise SystemExit("Only passed source runs can be exported; review the original receipts")
    if not (
        browser["research_run_id"]
        == strategy_browser["research_id"]
        == research["id"]
        == strategies["research_id"]
    ):
        raise SystemExit("Research, browser and strategy evidence do not describe the same run")
    shots = {
        "research.png": "strategy-browser/01-research.png",
        "strategies.png": "strategy-browser/04-strategy-results.png",
        "paper-trading.png": "browser-final/07-sell-filled.png",
    }
    for source in shots.values():
        if not (args.input / source).is_file():
            raise SystemExit(f"Missing original screenshot: {source}")
    summary = {
        "recorded_at": strategy_browser["finished_at"],
        "publication_note": "Measured historical demo, not a fresh run at export time. Raw announcement text, provider responses, local paths and full ledgers are intentionally omitted.",
        "snapshot": research["snapshot"],
        "research": {
            "id": research["id"],
            "task": research["task"],
            "profile": research["profile"],
            "status": research["status"],
            "elapsed_ms": research["elapsed_ms"],
            "native_queries": len(research["queries"]),
            "http_batches": {
                stage: sum(c["stage"] == stage for c in research["model_calls"]) for stage in ["fast", "slow"]
            },
            "slow_items": sum(c["items"] for c in research["model_calls"] if c["stage"] == "slow"),
            "events": [
                {
                    k: e[k]
                    for k in ["symbol", "plan_id", "update_id", "available_at", "display_label", "status"]
                }
                for e in research["events"]
            ],
        },
        "browser": {
            "passed": browser["passed"],
            "browser": browser["browser"],
            "steps": [s["step"] for s in browser["steps"]],
            "errors": browser["browser_errors"],
            "failed_requests": browser["failed_requests"],
        },
        "strategy_browser": strategy_browser,
        "manual_account": {
            k: account[k] for k in ["day", "initial_cash", "cash", "realized", "frozen_cash", "positions"]
        },
        "strategies": {
            "executed_at": strategies["executed_at"],
            "protocol": strategies["protocol"],
            "protocol_sha256": strategies["protocol_sha256"],
            "limitations": strategies["limitations"],
            "rows": [
                {
                    k: r[k]
                    for k in [
                        "name",
                        "holding_sessions",
                        "initial_cash_fen",
                        "final_cash_fen",
                        "pnl_fen",
                        "deployed_return",
                        "account_return",
                        "max_drawdown",
                        "fees_fen",
                    ]
                }
                for r in strategies["rows"]
            ],
        },
        "original_software_checks": {
            "passed": checks["passed"],
            "finished_at": checks["finished_at"],
            "source_unchanged": checks["source_unchanged"],
        },
        "source_receipt_sha256": {
            str(p.relative_to(args.input)): sha256(p.read_bytes()).hexdigest()
            for p in [
                args.input / "browser-final/research.json",
                args.input / "browser-final/report.json",
                args.input / "strategy-browser/results.json",
                args.input / "checks-final/checks.json",
            ]
        },
        "screenshots": {
            name: sha256((args.input / source).read_bytes()).hexdigest() for name, source in shots.items()
        },
    }
    args.output.mkdir(parents=True, exist_ok=True)
    for name, source in shots.items():
        shutil.copyfile(args.input / source, args.output / name)
    (args.output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        json.dumps(
            {"exported": len(shots), "research_id": research["id"], "output": str(args.output)},
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
