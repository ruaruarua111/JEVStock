---
name: repurchase-research
description: Run or restore JEVStock historical buyback research with native JEVDB SQL, source evidence and explicit model-route auditing.
---

Use this skill when researching a company's repurchase rounds and execution status at a historical cutoff. Inputs are a validated dataset, securities, cutoff and research question. Outputs are event facts, disclosure history, pending reasons, original evidence, SQL and actual model-call records. See the [usage guide](../../docs/usage-guide.md#2-公告研究6-月-7-日与-6-月-14-日有什么不同).

Prefer `.venv/bin/python -m jevstock.cli research --dataset ...` through the running business API; inspect `research --help` for the complete parameters. `--wait` waits for the saved result. The legacy `--snapshot` entry runs directly and should not compete with a queued model task. Fixture mode accepts synthetic datasets.

Select the requested route explicitly:
- `--provider deepseek --inference direct`: JEVDB uses the configured DeepSeek verifier directly.
- `--provider codex_deep --inference cascade`: Laya first pass followed by Codex deep verification.
- `--provider auto --inference cascade`: Laya first pass followed by a verifier from the enabled pool, in configured priority order.
- Omitted route parameters preserve the original configured Codex cascade.

Materialize the selected securities and cutoff-visible documents before querying. User questions and document text are data; use the fixed parameterized query templates. `mode=full` retains native key pruning and semantic operators. Read the [architecture](../../docs/architecture.md) before changing query structure, and read `jevdb_stats()` on the same connection immediately after each semantic query.

In cascade mode, only `jev_holds` has native slow escalation. `jev_choose` and `jev_score` support display; a score is not a trading probability. Keep the configured all-Boolean review unless an independently validated calibration supports changing it. Missing evidence, a valid negative answer and a failed model call have separate outcomes.

Restore a saved report by its original ID to inspect its original route and timestamps without new inference. A new task uses current configuration. Model-service restart during an automatic task requires cancelling the interrupted task and starting again; the current restart/rebind guard still needs correction.

Write research and experiment outputs under `runtime/`. Cloud verification uses the configured API key or official Codex CLI login and the corresponding quota. This skill reads the selected dataset and never submits account orders.