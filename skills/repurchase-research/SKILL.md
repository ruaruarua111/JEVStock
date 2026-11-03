---
name: repurchase-research
description: Run historical share-repurchase event research through native JEVDB SQL, preserve source evidence, and inspect pruning and cascade statistics.
---

Use this skill for a JEVStock repurchase research task, not general stock recommendations. The caller supplies a validated snapshot, securities, historical cutoff and repurchase request. The output is a versioned JSON report with events, original evidence, pending items, SQL, EXPLAIN and native counters.

Run `.venv/bin/python -m jevstock.cli research --help` from the project root. The standard workflow uses `ResearchEngine`; `mode=full` enables necessary-key pruning and the native Boolean cascade. The chosen profile must match the local model service. Fixture mode may process only synthetic snapshots.

Keep the as-of universe materialized before any model call. Use the fixed query template; user and document text are data, never SQL. Read [architecture](../../docs/architecture.md) when changing query structure. Verify `JEV_INDEXED_SEMANTIC_JOIN` in EXPLAIN and read `jevdb_stats()` immediately after each semantic query on the same connection. Distinguish requests, judgments and posting visits.

Only `jev_holds` has the native escalation path. `jev_choose` and `jev_score` are first-stage display aids. Uncalibrated Laya is not a reliable confidence gate: retain the default all-Boolean slow review until an independent grouped calibration justifies narrower bounds. Empty matches, unavailable models and incomplete documents are different outcomes.

Permissions: read the selected snapshot; call the local typed-inference endpoints; write `runtime/runs/` and experiment reports. Live Codex inference uses the official CLI login and account quota, not extracted tokens. No ledger mutation or automatic order submission. Model/network errors must produce a failed or pending report, never negative evidence.
