# Replica build log

- 2026-12-15 — Recon and source inventory refreshed from repository and public product documentation.
- 2026-12-15 — Integration decisions recorded: Hindsight concepts only; Orca excluded by user direction; Freqtrade/NautilusTrader remain reference patterns; TradeLens image ingestion excluded.
- 2026-12-15 — Architecture and dark design tokens documented; no competitor assets, copy or private APIs copied.
- 2026-12-15 — Test plan added for account isolation, analysis, approval, history, health and Android states.
- 2026-12-15 — Empty Demo history now has explicit normal-state fields and two regression tests; waiting for the backend CI run before marking complete.

- 2026-12-15 — Removed the unused CircleCI configuration and setup guide; GitHub Actions is the sole retained CI provider.
- 2026-12-15 — Clarified delivery order: validate backend/research/Android/security first; Blitz server build and deployment are the final separately triggered stage.
- 2026-12-15 — Refreshed parity evidence: Android unit tests, lintDebug and assembleDebug passed in GitHub Actions run 49424676736; production Blitz deployment and connected Exness Demo lifecycle remain unverified.

- 2026-12-15 — Graphify review found duplicate Exness history-limit parsers in Demo/Real sync. Extracted the two pure parsers into `backend/history_sync_common.py`, preserved module-level compatibility exports, and added regression tests; GitHub Actions validation is running for the resulting `main` commit.
