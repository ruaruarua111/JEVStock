"""Apply the predeclared research-demo protocol; no model output is precomputed."""

import argparse
import json
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from jevstock.config import ROOT
from jevstock.data import load_snapshot
from jevstock.strategies import completion_signal, simulate


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--research", required=True, type=Path, help="本轮真实研究 JSON")
    parser.add_argument("--output", type=Path, default=ROOT / "runtime/real-demo/strategies")
    args = parser.parse_args()
    snapshot = load_snapshot(ROOT / "data/local/saic-repurchase-2024.json")
    source = args.research.read_bytes()
    report = json.loads(source)
    protocol_file = ROOT / "data/evaluation/saic-strategies.json"
    protocol = json.loads(protocol_file.read_text(encoding="utf-8"))
    signal = completion_signal(snapshot, report)
    args.output.mkdir(parents=True, exist_ok=True)
    results = []
    for n in [protocol["primary_holding_sessions"], *protocol["sensitivity_holding_sessions"]]:
        results.append(
            simulate(
                snapshot,
                args.output / "ledger.sqlite",
                f"完成公告-持有{n}日",
                protocol["quantity"],
                signal=signal,
                holding_sessions=n,
            )
        )
    for label, kind in [("窗口买入持有", "buy_hold"), ("持有现金", "cash")]:
        results.append(
            simulate(snapshot, args.output / "ledger.sqlite", label, protocol["quantity"], baseline=kind)
        )
    receipt = {
        "executed_at": datetime.now(UTC).isoformat(),
        "snapshot_sha256": snapshot.digest,
        "research_id": report["id"],
        "research_sha256": sha256(source).hexdigest(),
        "protocol": protocol,
        "protocol_sha256": sha256(protocol_file.read_bytes()).hexdigest(),
        "rows": results,
        "limitations": "One retrospectively selected event and 19 sessions; 100 shares on 100,000 CNY cash (~1.4% exposure). No efficacy, significance, Sharpe or annualized-return claim. Buy-and-hold has different exposure duration; it is descriptive, not a causal control.",
    }
    (args.output / "results.json").write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    for row in results:
        print(
            json.dumps(
                {
                    k: row[k]
                    for k in [
                        "name",
                        "pnl_fen",
                        "deployed_return",
                        "account_return",
                        "max_drawdown",
                        "fees_fen",
                    ]
                },
                ensure_ascii=False,
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
