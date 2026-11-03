---
name: paper-trading
description: Operate or inspect JEVStock's deterministic historical paper account when the user explicitly requests a simulated order, cancellation, or replay step.
---

Operate the `Ledger` interface in `src/jevstock/trading.py` or the local simulation page. Inputs: account, symbol, buy/sell, integer quantity, decimal limit and unique request key. Outputs: accepted/open order or explicit rejection; on replay, fills/expiry, cash events, lots and daily equity.

Research results do not authorize an order. Use the user's requested simulated action; preserve the same request key when retrying it. A repeated key with a different payload is an error. Advancing the clock likewise requires one stable key per intended step.

The supported market is ordinary Shanghai main-board shares under `sse-main-2026-07-paper-v1`. Read [market assumptions](../../docs/market-rules.md) for the exact T+1, tick, board-lot, next-open execution, fees, slippage and exception rules. Do not silently extend these to ST, STAR, IPO exceptions, leverage, real trading or corporate actions.

Use integer fen and the transactional API. Never edit account tables manually, bypass frozen reservations, revise a snapshot already bound to an account, or ask a model to calculate authoritative fills. Verify cash equals summed cash events and that a failed replay left cash, holdings and clock unchanged.

Permissions: mutate only the requested local simulated account. There is no broker connector. Dependencies: Python decimal and SQLite. Preserve rejection reasons and the immutable rules/snapshot identity in exports. Existing user authorization for the same action carries across retries; no extra approval step is introduced by this skill.
