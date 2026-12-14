# Trade Signal Lab — Replica Test Plan

## F01 — Account selection and isolation
- F01-H1: select Demo, load Demo status/history, verify account label and data fingerprint.
- F01-H2: switch to Real; active Demo cycle finishes before selection changes.
- F01-E1: Real has no profile; no broker request and no critical alert.
- F01-E2: one account API returns 502; the other account status remains independently readable.
- F01-E3: restart service; restore durable account state without rearming new entries.
- F01-N1: attempt to use Demo proposal against Real; server rejects.

## F02 — Market data and analysis
- F02-H1: supported timeframe and 512+ fresh candles reach all eight engines.
- F02-E1: fewer than 512 candles; fusion returns WAIT.
- F02-E2: stale or non-monotonic candles; reject input.
- F02-E3: one engine missing or metadata mismatch; no signal promotion.
- F02-E4: higher timeframe conflicts; WAIT; lower timeframe cannot reverse higher plan.
- F02-N1: unsupported 1d/1w/1M timeframe; reject.

## F03 — Approval and execution safety
- F03-H1: Demo candidate passes server-side gates; user approval is recorded.
- F03-E1: Real remains disabled by default even when Demo is enabled.
- F03-E2: missing SL or TP, volume above 0.01, daily loss limit or open-position limit; block.
- F03-E3: stale quote, expired confirmation token or duplicate idempotency key; block/reconcile.
- F03-E4: API returns accepted; UI must not call it final until Exness confirms operation.
- F03-N1: workflow approval cannot send a broker order.

## F04 — History and learning
- F04-H1: completed empty Demo history returns history_state=no_history_yet, not an error.
- F04-H2: balance/open-only history returns history_without_closed_trades.
- F04-E1: missing has_more completion flag; do not advance cursor.
- F04-E2: missing/non-advancing pagination cursor; fail closed.
- F04-E3: 502/429 remains an upstream/rate-limit failure; never label it as empty history.
- F04-E4: Real ledger and proposals never include Demo rows; reverse direction also tested.
- F04-N1: incomplete costs or unverified currency/position semantics; do not learn net PnL.

## F05 — Health and recovery
- F05-H1: backend, Exness, local AI, providers and internet each show independent status.
- F05-E1: provider failure does not masquerade as local AI success.
- F05-E2: internet probe reports available only after the actual endpoint returns usable content.
- F05-E3: Blitz sleep/restart preserves durable records; status reports sleep/recovery honestly.
- F05-E4: Android notification permission denied; monitoring can continue but approval workflow is not armed.

## Android UI state pass
- Every primary screen: loading, populated, empty, stale, error, no permission and offline states.
- 390dp phone width and wider layout; long Arabic text and right-to-left direction.
- Keyboard/focus and TalkBack labels on interactive controls.
- No camera/image upload flow; no client-side trading engine.
- Do not use a debug-signed APK as an in-place update.

## Evidence policy
A test is passed only with an actual CI or local test result tied to the exact commit. A mocked test proves application logic, not real Exness account behavior or Blitz deployment.
