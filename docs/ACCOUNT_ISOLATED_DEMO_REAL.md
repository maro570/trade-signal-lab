# Exness Demo/Real account isolation

## Operating model

Only one Exness account is selected for the automatic trading cycle at a time. The user may switch between Demo and Real without requiring engines or strategies to be disabled. The selected account's saved state is resumed; the other account's state remains stored and is not advanced by the trading cycle.

The account selector is not an arming control. Switching waits for an in-flight broker cycle to finish, disarms both the account being left and the account being selected, and clears only their pending trade approvals before changing the active account. Saved settings, scan cursors, risk-day history, counters and learning evidence remain intact. A user must manually re-arm after reviewing the selected account. Switching never sends an order or closes an existing broker position. Closing the Android app alone does not stop the server-side scheduler; use the server Stop control or account switch to disarm it.

## Durable account state

`backend/auto_live.py` stores account-prefixed keys in the existing SQLite table. Legacy unscoped state is copied idempotently into the account recorded by its old `account_mode` value (Demo when absent), in one SQLite transaction with a completion marker. An interrupted/partially completed migration is resumed without overwriting namespaced values; original legacy rows are retained for recovery. The state includes scan and candle cursors, last decision, candidate/approval state, cooldown, counters, risk-day values, and armed/research flags.

A backend restart continues to fail closed: both accounts are disarmed and stale pending candidates are cleared. This is a deliberate execution-safety rule, not an account-switch reset.

## Independent configurations

Engine and strategy configuration stores use separate SQLite paths for Demo and Real. The old default configuration path remains Demo for backward compatibility. Real receives its own default configuration and revision history. All eight required engines and six strategies remain in the configuration catalog for both accounts.

Authenticated configuration APIs accept `account_mode=demo|real`. Android reads the configuration, history, central-controller status, and pending learning proposals for the currently selected account.

## Learning evidence

- Demo strategy proposals continue to use cost-inclusive closed Demo trade evidence and Demo-tagged forward forecasts.
- Both accounts journal engine forecasts only from a verified complete batch containing all eight required engines, on the same closed-candle window and with explicit account provenance. Legacy rows without complete-ensemble provenance are retained but excluded from learning. Engine-weight proposals compare only verified records from the selected account and only comparable symbol/timeframe/horizon groups.
- Both accounts journal non-WAIT strategy signals and resolve them against later closed market candles. Flat outcomes are excluded from directional accuracy and from the minimum directional-sample gate; total, directional, and non-directional sample counts remain separately visible.
- Forward signal accuracy is not profitability and is not net P&L. Real closed-trade outcome tuning remains blocked until commissions, fees, swaps, currency conversion, position linkage, and strategy attribution are verified.
- Research bundles preserve the safe `account_mode` field. The research-evidence API and Android performance screen filter forecast/engine research groups to the selected account; Demo history AI review receives Demo-only research evidence, and the caller-supplied strategy optimizer is omitted from Real reports.
- The phone forecast-performance endpoint is account-scoped and accepts only 1m/5m/15m/30m/1h/4h; daily and higher timeframes are excluded.
- Proposals are stored with account mode. Approval updates only that account's engine/strategy configuration and still requires an explicit user decision. No proposal automatically sends orders.

## Safety boundaries

The existing Exness execution guards remain authoritative: explicit Real authorization, per-trade approval policy, lifecycle reconciliation, idempotency, volume limits, one-position limits, daily request/loss limits, and mandatory stop-loss/take-profit checks. This change does not enable unattended Real trading or bypass those checks.

## Validation

The current public-repository CI runs backend regression tests, research validation, Cloudflare Worker checks, and an unsigned Android debug validation workflow. The Android workflow runs unit tests, lint, and a debug APK build; it never signs or publishes a release.

Local equivalents:

```bash
cd backend && python -m pytest -q
cd ../android && ./gradlew testDebugUnitTest lintDebug assembleDebug
cd ..
node --check cloudflare/worker.js
node --test cloudflare/worker.test.mjs
```

A passing debug build is not a signed in-place Android update. Production updates still require the original signing key and a separately approved release process.
