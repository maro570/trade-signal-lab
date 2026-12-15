# Trade Signal Lab — Replica Architecture

## System boundary

- Android (Kotlin + Jetpack Compose): presentation, monitoring, notifications and explicit approval UI.
- FastAPI backend: authoritative account state, Exness adapter, candle validation, eight-engine orchestration, six strategy families, fusion, risk, audit, learning and provider routing.
- Durable state: SQLite databases/files under the verified persistent data directory; encrypted Exness profiles per account.
- Hosting: existing Blitz deployment; Cloudflare Worker is the edge proxy. No hosting migration is implied.
- External integrations: Exness API for broker data/execution; Gemini, Groq, Cloudflare, Z.AI and local llama.cpp for advisory AI. FreeLLMAPI remains inactive until its key and model configuration are supplied.

## Core data boundaries

Every trading/learning row must include account_mode (demo or real; system events explicitly marked system), account fingerprint (never raw credential/API key), instrument, supported timeframe (1m, 5m, 15m, 30m, 1h, 4h), source timestamp/freshness, engine/strategy/config revision, source/input hash, evidence quality and eligibility.

Demo and Real use separate history ledgers, account-scoped configs, proposals, forward-forecast evidence and execution journals. Shared code may normalize events but must not merge datasets.

## API and execution boundaries

1. Android requests account-scoped read-only status and analysis.
2. Backend validates profile identity, gateway, instrument, timeframe, candle count (512 for each required engine), timestamp monotonicity and freshness.
3. Engines execute sequentially under the host memory budget; missing or mismatched outputs block fusion.
4. Strategy families contribute one family vote each; correlated indicators within a family do not multiply votes.
5. Higher timeframes constrain lower timeframe plans. Conflicting higher-timeframe evidence returns WAIT.
6. Risk and approval gates execute on the server. The client cannot grant permission by changing UI state.
7. Accepted broker requests remain pending until correlated Exness operation status confirms final outcome.
8. Every state transition and approval is durably journaled.

## Memory design (Hindsight-inspired, SQLite-backed)

- Retain: structured operational events, model/forecast observations, trade lifecycle events and approved config proposals.
- Recall: deterministic, bounded retrieval filtered by account mode, account fingerprint, event type, time range and permission.
- Reflect: optional AI summary over sanitized aggregate evidence only. It is advisory and must reference source event IDs internally.
- Never place secrets, raw account IDs, raw deal identifiers or unverified AI claims in shared memory.
- Memory lookup failure must not block market analysis or broker safety gates.

## Resource and dependency policy

- Do not load all eight model environments into memory simultaneously; use sequential execution and bounded workers.
- No new Postgres, vector DB, Hindsight daemon, Nautilus Rust engine or second trading bot on the current host without a measured RAM/CPU/storage budget.
- Keep Python 3.12 compatibility for current Blitz runtime.
- Pin and hash dependencies through existing uv lock files.
- Do not add another broker abstraction or replace Exness-specific risk/approval behavior.

## Delivery order

1. Run GitHub Actions backend regression, Python/Worker security, secret scan and research validation.
2. Run Android unit tests, lint and debug build; verify release signing continuity separately with the original signing key.
3. Resolve every blocking failure and freeze the exact validated commit.
4. **Final stage: trigger the Blitz server build/deployment for that exact commit only after validation is green.**
5. Verify deployed commit identity, health, provider/broker probes and persistent storage; record the evidence.
6. Keep Real trading disabled until the user explicitly authorizes it after Demo validation.
