---
name: stock-data
description: Prepare or inspect JEVStock company datasets through validated imports or targeted public-source collection, including provenance and trading readiness.
---

Use this skill to add company announcements, unadjusted daily prices and a trading calendar to JEVStock. The input is a user-selected company pool and historical interval, or JSON/CSV/PDF files with metadata. The output is a versioned dataset, source hashes, validation results and missing fields.

Work from the repository root in Linux/WSL. The default website's data-library import dialog uses the business API. For CLI collection, start that API first, then inspect `.venv/bin/python -m jevstock.cli collect --help`; `datasets` lists the saved dataset IDs. Legacy `validate`, `import-csv`, `fetch-announcement` and `fetch-quotes` remain file-based tools. Formats and required fields are in the [data contract](../../docs/data-contract.md).

Choose companies by confirmed name and code. Dates select the observation window; plan dates come from announcements. Collection queries source catalogues, downloads PDFs, compares price sources and records calendar coverage. A language model may suggest a search lead, but fetched source content supplies the data. Preserve partial successes and each failed source.

Keep publication precision: a date-only disclosure becomes visible on the next supplied trading day. Save full extracted text and PDF/text hashes. Use `plan_keys` only for an explicit, checked reference, with its original substring in `key_evidence`; unknown keys remain null. Missing OCR, incomplete text and conflicting fields remain pending.

Check the dataset's separate research and trading capabilities. Unknown ST, suspension, exceptional price-limit or corporate-action flags block the affected trading dates even when announcements are usable.

Write only the requested dataset and local collection outputs. Secrets, raw PDFs and source responses stay in ignored local directories. Data access and redistribution follow the source terms. This workflow does not alter account ledgers.