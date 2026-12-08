# Durable Exness Demo deal-history ledger

## Implemented in this change

- The backend now reads the saved **Demo** profile only and verifies that the returned account identity matches that profile before syncing.
- It reads the current account's `getDealsHistory` request-shape limits from `GET /v1/configuration/accounts/{account_id}/limits`.
- The interactive `GET /exness/accounts/{account_mode}/deals` history view uses the same published `history_age_days` and `history_range_days` values, caches them briefly, and clamps the requested window with a five-minute clock-skew margin; the response reports the effective range and whether it was clamped.
- It requires both published `history_age_days` and `history_range_days`; missing limits stop the sync instead of guessing an unlimited range.
- It walks the full currently API-permitted age window in date chunks no longer than the published range limit, then follows opaque cursors without combining filters.
- Every deal type returned by Exness is persisted, including open/close and balance/fee-related deal types. This is broader than the strategy-learning cohort.
- Historical closed orders (filled, cancelled, rejected) are ingested separately through Exness' documented orders-history endpoint, with a separate durable cursor and order-ID idempotency.
- Position events are reconciled by `position_id`: open/partial-close volumes, close profit, signed commission values, swap fees, and admin fees are retained as separate components. Missing values are explicit blockers, never zero.
- Each page's raw deal records and its next cursor are committed in the same SQLite transaction. A process restart resumes from the durable cursor; duplicate deal IDs are idempotent.
- The sync is bounded to ten pages per invocation, paces requests using the account-wide and `getDealsHistory` rate limits (with spare capacity reserved for other app calls), and runs from the existing periodic supervisor. It can also be advanced manually with the authenticated endpoint below.
- Closed deals are separately offered to the existing conservative strategy importer. It only learns fully matched, cost-complete, locally attributed closes. Missing fees, swap, commission, or a complete close volume are never silently treated as zero.

## Endpoints

All endpoints below require `X-Admin-Token: APP_CONFIG_TOKEN`.

- `POST /ai/supervisor/demo-history/sync`: advance one bounded, read-only history batch.
- `GET /ai/supervisor/demo-history/status`: show stored deal and historical-order counts, order-state counts, oldest/newest event, pending close-learning count, and both coverage states.
- `GET /ai/supervisor/demo-history/report`: preview a privacy-minimized aggregate report, including event types, instrument/month activity, gross close profit before costs, and missing-cost indicators. It does not expose deal IDs or claim net PnL.
- `POST /ai/supervisor/demo-history/review`: after both the API-permitted deals and closed-orders history windows are complete, ask each configured and free-tier-confirmed AI reviewer (Gemini, Groq, Cloudflare, Z.AI) sequentially to audit the same aggregate evidence and current engine/strategy settings. It never writes settings or submits orders.

## Persistence

- Optional path: `TSL_DEMO_HISTORY_DB_PATH`.
- Default: `TSL_DATA_DIR/demo_history.sqlite3` (or `backend/data/demo_history.sqlite3` when `TSL_DATA_DIR` is unset).
- SQLite uses WAL, a busy timeout, an account fingerprint rather than the raw account number, and a unique key per account + deal ID.
- Configure the database path on Blitz's durable mounted volume before relying on it across container replacement. A successful SQLite write alone does not prove durable-volume persistence.

## Exact coverage meaning and limitations

A completed sync means all pages in the **current Exness-published history-age window** have been read across the API-published range chunks. It does **not** prove lifetime account-history completeness: Exness states that configured request limits do not guarantee historical retention or that records exist for the entire allowed period.

This change stores all deal event types and the historical closed-order collection. It also aggregates position-level lifecycle and cost components. The review gate waits for both history windows. It deliberately does **not** calculate net PnL yet: Exness commission sign semantics and account-currency mapping must be verified against authoritative behavior before adding signed commissions to gross profit. Active/pending orders are not returned by historical order history; they are only present in the current trading snapshot. Until that is implemented, incomplete-cost trades remain excluded from strategy optimization. Manual/external trades remain visible in the raw deal ledger but cannot be assigned to an app strategy without reliable attribution.

The four-agent review endpoint is now available, but no actual account history has yet been reviewed. The user must first save and verify a Demo profile, allow both deals and closed-orders API-permitted history windows to sync, and then invoke the review endpoint. The providers receive aggregate evidence and configuration snapshots, not raw deal IDs or account credentials. No Real-account data is used for learning, no Real settings are changed, and no order is sent by this sync.
