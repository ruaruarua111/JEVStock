"""Fresh real JEVDB/Laya/Codex comparison against pre-authored reference labels."""

import argparse
import json
from datetime import UTC, date, datetime
from pathlib import Path

import httpx

from jevstock.config import ROOT, Settings
from jevstock.data import load_snapshot
from jevstock.experiments import benchmark


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--output", type=Path, default=ROOT / "runtime/acceptance/models.json")
    args = parser.parse_args()
    config = Settings(profile="live")
    health = (
        httpx.get(config.fast_url.removesuffix("v1/") + "health", trust_env=False, timeout=5)
        .raise_for_status()
        .json()
    )
    if health["profile"] != "live" or health["fast"] != "LayaRunner" or health["slow"] != "CodexRunner":
        raise SystemExit("Real Laya and Codex are required; no fixture fallback")
    started = datetime.now(UTC).isoformat()

    def progress(row):
        print(
            json.dumps(
                {
                    k: row[k]
                    for k in (
                        "mode",
                        "repeat",
                        "run_id",
                        "status",
                        "elapsed_ms",
                        "quality",
                        "slow_http_calls",
                        "slow_decisions",
                    )
                },
                ensure_ascii=False,
            ),
            flush=True,
        )

    result = benchmark(
        load_snapshot(ROOT / "data/demo/snapshot.json"),
        config,
        date(2026, 10, 15),
        args.repeats,
        ROOT / "data/evaluation/repurchase-labels.json",
        progress,
    )
    result.update(started_at=started, finished_at=datetime.now(UTC).isoformat(), health=health)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(str(args.output), flush=True)
    if any(r["status"] == "failed" or r["slow_http_calls"] is None for r in result["results"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
