---
name: paper-trading
description: Inspect or operate a JEVStock historical simulation account for an explicitly requested order, cancellation or trading-day advance.
---

Use the simulation page or business API for account operations. `src/jevstock/trading.py` implements the transactional Ledger. Inputs include the account, symbol, buy/sell side, integer quantity, decimal limit and stable request key. Outputs are an accepted order or rejection; advancing the calendar produces fills, expirations, cash events, lots and daily equity.

A decision report supplies a proposal. The user chooses whether to submit it, checks the order fields and confirms. Keep the originating decision/research ID when transferring a proposal into an account, and use the account's current date and version. Reuse the same request key when retrying one operation; a different payload with that key is an error.

Display the account-day reference price, supported limit range, available cash, holdings and sellable quantity before submission. Orders attempt execution at the next trading open when the account advances. Bought shares enter sellable quantity from a later trading session; the daily clock's extra delay is documented in the [market rules](../../docs/market-rules.md).

The dataset and account bind a rules version from `config/market-rules.json`. Use its checked date range and market scope rather than a fixed rules ID. Missing historical market flags or an unsupported date blocks the operation. ST, STAR, IPO exceptions, leverage, real trading and corporate actions require separate support.

Use integer fen and the existing Ledger/API methods for authoritative accounting. Preserve frozen cash/lots, snapshot identity and atomic rollback. A failed advance leaves the account date, money and holdings unchanged. Model output does not calculate fills or override these checks.

Mutate only the requested local simulated account; inspect other accounts read-only. SQLite stores account history locally. Existing authorization carries across retries of the same intended action. This project has no broker connection.