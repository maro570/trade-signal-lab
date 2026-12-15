# Replica build log

- 2026-12-15 — Recon and source inventory refreshed from repository and public product documentation.
- 2026-12-15 — Integration decisions recorded: Hindsight concepts only; Orca excluded by user direction; Freqtrade/NautilusTrader remain reference patterns; TradeLens image ingestion excluded.
- 2026-12-15 — Architecture and dark design tokens documented; no competitor assets, copy or private APIs copied.
- 2026-12-15 — Test plan added for account isolation, analysis, approval, history, health and Android states.
- 2026-12-15 — Empty Demo history now has explicit normal-state fields and two regression tests; waiting for the backend CI run before marking complete.

- 2026-12-15 — Removed the unused alternate CI configuration and setup guide; GitHub Actions is the sole retained CI provider.
- 2026-12-15 — Clarified delivery order: validate backend/research/Android/security first; Blitz server build and deployment are the final separately triggered stage.
- 2026-12-15 — Refreshed parity evidence: Android unit tests, lintDebug and assembleDebug passed in GitHub Actions run 49424676736; production Blitz deployment and connected Exness Demo lifecycle remain unverified.

- 2026-12-15 — Graphify review found duplicate Exness history-limit parsers in Demo/Real sync. Extracted the two pure parsers into `backend/history_sync_common.py`, preserved module-level compatibility exports, and added regression tests; GitHub Actions validation is running for the resulting `main` commit.

- 2026-12-15 — Backend regression run `49428337327` passed **673 tests** after the shared history parser and streamed-body perimeter changes; Ruff/Mypy advisory and Cloudflare Worker security checks passed in run `49428337465`.
- 2026-12-15 — Added an ASGI receive-layer request-body byte counter; streamed payloads over `TSL_MAX_REQUEST_BYTES` return 413 even without a Content-Length header. The failing regression test was observed first, then passed in the 673-test suite.
- 2026-12-15 — Cloudflare Worker validation including Wrangler dry-run passed in run `49428471860`; isolated research tests and Promptfoo safety assertions passed in run `49428465220` (dependency-resolution job pending at review time).
- 2026-12-15 — Research stack validation run `49428465220` completed successfully: chronological rolling-origin/drift tests, Promptfoo safety assertions, isolated dependency installation and `pip check` all passed.

- 2026-12-15 — Last observed Blitz build `49425065131` (commit `708906c`) was cancelled during Docker image construction; the report callback received HTTP 409 after cancellation. It is not evidence of a code failure or a successful deployment. A new Blitz-triggered build is still required for current `main`.
