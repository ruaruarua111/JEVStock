---
name: stock-data
description: Import and validate source-traceable A-share announcement and unadjusted daily-price snapshots for the JEVStock prototype.
---

Use this skill when preparing a JEVStock snapshot. Work from the project root in WSL with `.venv/bin/python -m jevstock.cli`.

Inputs: an operator-selected SSE/CNINFO PDF URL plus announcement metadata; or an audited JSON/CSV snapshot. Outputs: validated `Snapshot` JSON, source-text SHA256 and cached PDF hash. The schema and examples are in [the data guide](../../docs/data-contract.md).

Use `validate`, `import-csv`, `fetch-announcement`, or `fetch-quotes`. Read `--help` for the chosen command. `fetch-quotes` deliberately stages ST, exceptional price-limit and corporate-action flags as blocked until checked against the selected historical window. AKShare's license does not grant rights to redistribute its upstream market data.

Preserve original publication precision. A date without a time becomes visible on the next supplied trading day. Use complete text; failed extraction, partial text and overlong documents remain pending. Never label a hand-picked excerpt as a complete announcement.

Supply `plan_keys` only for audited explicit references to the plan that is the subject of the disclosure. Cite the original substring in `key_evidence`. A merely mentioned background plan is insufficient. Use `null` for unknown keys; do not manufacture a key with a language model.

Permissions: write the requested project snapshot and `data/local/`; fetch only the operator-selected public data sources. No broker, credentials, account ledger, or trading side effects. Dependencies: Pydantic; optional AKShare and pypdf. If a source fails, preserve the error and use an explicitly supplied snapshot instead of inventing data.
