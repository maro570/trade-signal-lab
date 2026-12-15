# Trade Signal Lab Reliability and Professionalization Design

## Intent

Make Trade Signal Lab a reliable, professional Exness-first trading research and monitoring system. The Android app is the operator dashboard; the Blitz-hosted FastAPI service remains the system of record and runs the local llama.cpp coordinator and isolated forecasting engines. Cloudflare Worker remains the edge gateway to the backend.

## User outcomes

- A clear, compact dark navy/emerald Android dashboard with truthful connection, analysis, engine, provider, and Demo/Real status.
- Reliable Exness market-data collection and useful handling of empty history, rate limits, malformed candles, and upstream 502/503 responses.
- Eight approved forecasting engines and six strategy families operate as one research pipeline; incomplete engine consensus fails closed to WAIT.
- Demo-only learning uses closed, cost-reconciled evidence. Every settings proposal is visible, evidence-backed, and requires explicit approval.
- Local AI remains server-only, advisory, read-only, and coordinated with engine inference under the existing memory ceiling.
- CI reports the actual quality findings and stores evidence; a green command exit is not misrepresented as zero technical debt.
- Android updates are built only with the original release signing key; debug APKs remain test-only.

## Goals

1. Restore truthful, reproducible CI coverage for Python, Android, and Cloudflare Worker code.
2. Make Desloppify findings downloadable and triageable, then fix verified security and reliability findings in small batches.
3. Harden Exness polling and history synchronization without treating an empty Demo history as a critical failure.
4. Preserve strict separation of Demo learning and Real monitoring, with no autonomous settings or trading changes.
5. Improve Android operational feedback and UI structure without breaking notification deep links, account selection, or signed updates.
6. Keep Cloudflare configuration consistent with the repository and protect query strings in observability logs.

## Non-goals

- No broker other than Exness; no Olympic Trade or MT5 integration.
- No enabling Real execution, automatic trade sending, or changing any risk limit.
- No ninth forecasting engine, no excluded Moirai/TimesFM runtime, and no wholesale merge of stale feature branches.
- Do not reintroduce DeepSeek, Fortytwo, Anthropic, or TokenRouter. FreeLLMAPI remains an optional, disabled-by-default provider; enable it only after its own server-side key, base URL, model allowlist and connectivity are verified.
- No Cloudflare-hosted substitute for the server-local llama.cpp model.
- No paid infrastructure, RAM upgrade, or heavyweight model installation.

## Hard constraints

- Keep exactly these eight engines: chronos_bolt_tiny, chronos_2, granite_ttm_r2, kronos_mini, toto_2_22m, toto_2_4m, tirex, sundial_base_128m.
- Keep exactly six strategies: bollinger_rsi_mean_reversion, donchian_atr_breakout, ema_directional_efficiency_trend, liquidity_sweep_reversal, macd_roc_momentum, volatility_expansion.
- Use only 1m, 5m, 15m, 30m, 1h, and 4h.
- Require 512 closed candles for the eight-engine ensemble; any incomplete engine batch produces WAIT.
- Keep Demo and Real evidence separate. Only closed, fully correlated, cost-complete Demo deals may inform strategy learning. Real remains monitoring/reconciliation only.
- Keep manual approval ON; preserve max 0.01 lot, one open trade, three opening requests per UTC day, 2% daily loss, and mandatory SL/TP.
- Keep Gemini, Groq, Cloudflare provider integration, Z.AI, optional FreeLLMAPI (opt-in only), and the server-local llama.cpp coordinator.
- Respect the approximately 1.56 GB cgroup memory cap. Preserve /app/data, model weights, SQLite journals, and reports.
- Do not change credentials, APP_CONFIG_TOKEN, signing keys, or deployment secrets.
- Do not claim an APK is an installable update unless it is signed with the existing production key and its package/version identity is verified.

## Current evidence and findings (refreshed 2026-12-15)

- Backend regression previously passed with 666 tests on the recorded code commit.
- GitHub Actions Python critical Ruff, targeted Mypy and Cloudflare Worker security checks passed; Gitleaks passed on the validated Android/UI commit.
- Android unit tests, lintDebug and assembleDebug passed on app commit `5a4b8df`; the unsigned debug APK is test-only.
- The current CI provider is GitHub Actions only. Blitz server build/deployment remains a separate final stage and has not been verified from this session.
- docs/STRATEGY_ENGINE_CONTROL_AND_RESEARCH.md is stale: it says four engines minimum/five by default and says a subset is launched. Current code and tests require all eight approved engines.
- The Android app already has a four-stage operational progress card and a dark navy/emerald theme, but the primary dashboard remains concentrated in a very large MainActivity.kt and the progress card does not expose each engine's live state.
- The deployed Cloudflare Worker is an edge proxy to the Blitz backend, not a local LLM host. Its logs are enabled; traces remain disabled. Live query-string redaction was corrected to true while preserving existing logging and sampling settings.

## Approaches considered

1. **Bulk merge old feature branches:** rejected. Several UI and Exness branches are hundreds of commits behind main and diverged; wholesale merging risks reverting current safety, signing, and backend work.
2. **Direct edits to main and live services:** rejected. This makes regressions difficult to isolate and rollback.
3. **Incremental hardening directly on main with GitHub Actions verification:** current user-directed policy. Keep changes small and independently testable, commit only to `main`, and rely on the relevant GitHub Actions checks. The Blitz server remains the final separate delivery step.

## Delivery phases

### Phase 1 — CI truthfulness and audit evidence
- Export Desloppify status, open findings, and priority queue as GitHub Actions artifacts.
- Add Android unit-test and lint tasks to the debug build job.
- Keep Cloudflare Worker syntax and security validation in GitHub Actions.
- Correct the stale eight-engine contract documentation.
- Verify the relevant GitHub Actions runs and artifact outputs before proceeding.

### Phase 2 — Security triage and fixes
- Retrieve all detailed scanner findings from the new artifacts.
- Verify each security finding against source; distinguish true positives from false positives.
- Fix high-confidence issues with targeted tests; never suppress findings merely to improve scores.

### Phase 3 — Exness and backend reliability
- Trace the 502/503 and candle-payload paths, including retry, backoff, cursor persistence, and health semantics.
- Preserve non-critical empty Demo history behavior.
- Add regression tests for malformed payloads, rate limits, intermittent failures, and restart recovery.

### Phase 4 — AI, engines, and learning integration
- Verify all eight engines and six strategies are wired into the same research pipeline.
- Preserve sequential CPU inference and local-AI memory exclusion.
- Verify forward-only engine weight proposals and closed Demo-only cost-complete strategy learning.
- Keep every proposal approval-gated and fail-closed.

### Phase 5 — Android professionalization
- Preserve current navigation and notification behavior.
- Break the dashboard into focused Compose screens/components incrementally.
- Add truthful per-stage/per-engine progress, provider response/failure visibility, Demo/Real evidence separation, and actionable alert review.
- Run lint, unit tests, and APK build after each batch.

### Phase 6 — Release and deployment hardening
- Verify Cloudflare configuration matches Wrangler source-of-truth.
- Keep Worker logs and query redaction enabled; do not enable paid tracing without confirming cost.
- Build production APK only with the existing release signing key and verify package identity and checksum.

## Acceptance criteria

- GitHub Actions validates Python, Android, Cloudflare and secret scanning; Blitz deployment is performed last and verified separately.
- The current eight-engine contract is documented correctly and tested.
- No regression in Exness-only scope, six timeframes, risk limits, manual approval, or Demo/Real separation.
- Security findings are individually triaged with source evidence and regression tests for confirmed issues.
- Android lint and tests pass; the debug artifact is clearly labeled test-only.
- A release APK is only reported as installable after original-key signing and identity verification.
