# Trade Signal Lab — Replica Recon Map

> Internal product audit using the public Replica recon workflow. This is a clean-room product benchmark, not a clone of any competitor. Evidence is limited to this repository's current source and the public project documentation linked in `benchmark.md`. No competitor code, assets, copy, private APIs, or account data are copied.

## Scope

- Product: Trade Signal Lab Android client + Python/FastAPI backend.
- Broker scope: Exness only.
- Core loop: choose Demo or Real account -> fetch account/instrument/candle data -> run all required engines and strategy families -> validate evidence and risk -> show a signal or WAIT -> record evidence -> review Demo and Real learning separately -> require explicit approval before any protected change or live action.
- Platforms observed: Android client and backend API. Blitz deployment is separate and must be verified independently.

## Source inventory

| Source | Evidence used | URL |
|---|---|---|
| Current Android client source | navigation, account selector, top bar, operational pipeline | https://github.com/maro570/trade-signal-lab/blob/main/android/app/src/main/java/com/example/tradesignallab/MainActivity.kt |
| Current backend source | Exness, research, supervisor, AI, risk and history routes | https://github.com/maro570/trade-signal-lab/blob/main/backend/main.py |
| Exness API public overview | broker capability and account eligibility | https://get.exness.help/hc/en-us/articles/27866287512476-Exness-API |
| AlphaFX trading system | OANDA-based multi-timeframe, regime, risk, Monte Carlo and walk-forward patterns; no adapter import | https://github.com/amin-sharifi-github/alphafx-trading-system |
| Hindsight / Vectorize | retain/recall/reflect memory pattern; SQLite-backed adaptation only | https://github.com/vectorize-io/hindsight |
| Orca | evaluated agent IDE; deliberately excluded after user direction | https://github.com/stablyai/orca |
| Replica skills | clean-room app recon, architecture, design, test and parity workflow | https://github.com/Jakeschincariol/replica-skill |
| TradeLens: AI Chart Analysis | app store feature inventory for the exact previously referenced package | https://play.google.com/store/apps/details?id=com.forex.chart.analysis.ai |
| Forex AI - Trading Signals | public listing for live alerts and structured analysis UX | https://play.google.com/store/apps/details?id=com.aination.forexai |
| Chart AI - Trading Analysis | public listing for separate analysis and signal modes | https://play.google.com/store/apps/details?id=com.dlchartai.analyze |
| NautilusTrader | event-driven backtest/live parity pattern | https://github.com/nautechsystems/nautilus_trader |
| Freqtrade | dry-run, backtesting, hyperopt and ML research patterns | https://github.com/freqtrade/freqtrade |
| Trading-Signal-Server | multi-model signal, dashboard and backtest patterns | https://github.com/haidarali0/Trading-Signal-Server |
| Trading AI | regime-aware indicators, confidence and self-scoring | https://github.com/ralitabi/Trading-AI |
| Infinity Signal | confluence scoring, regime and multi-timeframe dashboard | https://github.com/ModernOps888/infinity-signal |
| Forex Trading Bot | session/news filters, regime selection, risk and learning loop | https://github.com/Abdrakib/forex-trading-bot |
| FX Signal Desk | family-level confluence and higher-timeframe authority | https://github.com/luciferalive/FX-Signal-Desk |
| Forex Research | no-lookahead, walk-forward and statistical uncertainty | https://github.com/st3fansrb/forex-research |
| Exness Python SDK (unofficial) | typed read-only contract ideas; not verified for production use | https://github.com/angru/exness-python |

## Screen inventory (observed in Android source)

| ID | Screen / surface | Entry | Purpose | Key states to verify |
|---|---|---|---|---|
| S01 | Home | bottom navigation: الرئيسية | selected account, connection, pipeline, latest signal | Demo/Real, connected/disconnected, no analysis, WAIT, stale data, error |
| S02 | Trades | bottom navigation: الصفقات | account-scoped orders/deals and history | empty history is normal, loading, partial pages, API error, account switch |
| S03 | Performance | bottom navigation: الأداء | engines/strategies/provider and outcome evidence | no sample yet, Demo evidence, Real evidence, insufficient sample, metrics |
| S04 | AI | bottom navigation: الذكاء | local coordinator, providers, analysis and supervisor | provider ready/unavailable, local model unavailable, internet probe true/false |
| S05 | Notifications | bottom navigation: التنبيهات | operational errors and approval proposals | warning, critical, pending approval, approved, rejected, resolved |
| S06 | Settings | top-right settings action | API/admin credentials, engine and strategy configuration | masked secrets, missing secret, validation failure, save/rollback |
| S07 | Account settings | Home header action | Exness Demo/Real credentials and connection test | configured, missing, invalid, gateway unavailable |
| S08 | Trading controls | إدارة التداول action | run state, approval mode, preflight and confirmation | stopped, Demo research, Real locked, pending approval, stop acknowledged |

The Android navigation currently exposes five bottom destinations; settings and account/trading controls are separate surfaces, not additional bottom tabs.

## Core flows

### F01 — Safe account selection and data isolation
1. Read current selected account.
2. Select Demo or Real.
3. Wait for current account cycle to finish; stop new submissions safely.
4. Preserve account-specific state and evidence.
5. Load the newly selected account's own snapshot, universe and history.
6. Confirm the displayed account and data source before analysis.
- Failure cases: stale account state, gateway unavailable, interrupted switch, duplicate account identifiers, empty history.
- Invariant: Demo and Real learning/evidence must never be merged.

### F02 — Evidence-backed analysis
1. Select instrument and supported timeframe.
2. Fetch sufficient candles and validate timestamps/source.
3. Run the eight required forecasting engines.
4. Run the six strategy families.
5. Require complete, consistent source metadata.
6. Fuse results; fail closed to WAIT when any required engine fails or evidence is inconsistent.
7. Persist forecast, signal, model and data provenance.
- Failure cases: fewer than 512 candles, stale candles, invalid payload, engine timeout, model version mismatch, incomplete metadata.

### F03 — Approval-gated action
1. Build a proposal from the signal and risk checks.
2. Enforce server-side authorization, SL/TP, lot, open-position, daily-request and daily-loss guards.
3. Show reason, evidence, risk and account mode.
4. Require approval for protected settings or any live order.
5. Record who approved, what was approved and the outcome.
- Failure cases: expired token, duplicate approval, stale quote, missing SL/TP, Real not explicitly enabled.
- Default: manual approval; unattended Real execution remains disabled.

### F04 — Demo/Real learning review
1. Read account-scoped closed deals/orders.
2. Normalize commissions, swaps, fees and net P&L where the source provides them.
3. Evaluate strategies and models separately per account mode.
4. Mark small samples as insufficient; never claim profitability from synthetic data or tiny samples.
5. Generate a proposed change with evidence, expected impact and rollback.
6. Apply only after explicit approval and record a revision.

### F05 — Operational monitoring and recovery
1. Probe server, Exness gateway, local AI and each provider independently.
2. Show last successful check and freshness, not a generic green badge.
3. Treat empty Demo history as a normal state.
4. Retry transient upstream failures with bounded backoff and visible status.
5. Preserve logs, journals, model files and encrypted account state across restarts.

## Data model (conceptual, not a migration)

- AccountProfile: mode, account fingerprint, encrypted credentials, gateway state.
- MarketSnapshot: account mode, instrument, timeframe, candle range, source timestamp, freshness.
- EngineRun: engine id/version, input hash, candle count, completion time, output and failure.
- StrategyEvaluation: family, config revision, regime, direction, confidence evidence, risk result.
- ForecastObservation: forecast id, horizon, predicted value/range, actual value, evaluation time.
- Signal: account mode, instrument, timeframe, direction/WAIT, evidence references, expiry.
- TradeEvidence: account mode, order/deal id, gross/net result, costs, timestamps, source.
- Approval: proposal id, approver, decision, expiry, applied revision, audit event.
- ProviderHealth: provider id, probe result, model, latency, last success and failure category.

All records that influence learning or trading must be scoped to the account mode and account fingerprint. Secrets must not appear in these records.

## Benchmark findings to apply (not copy)

1. Use one deterministic event/evidence contract from historical replay through Demo; only promote to Real after separate validation. NautilusTrader is the reference for backtest/live parity, not a broker adapter to install blindly.
2. Add dry-run and reproducible parameter evaluation patterns from Freqtrade, but do not import its crypto exchange assumptions or GPL code into this project.
3. Use regime-aware confluence and a visible WAIT/no-edge state rather than forcing BUY/SELL when evidence disagrees.
4. Count agreement by strategy family, not by the number of similar indicators; avoid double-counting correlated evidence.
5. Use higher-timeframe context as a constraint: a lower timeframe may refine an entry but must not silently reverse the higher-timeframe plan. The API resolver now ranks all six supported frames (1m/5m/15m/30m/1h/4h), records lower-frame evidence separately, and fails closed when higher frames disagree or oppose the primary.
6. Use walk-forward, out-of-sample and no-lookahead validation; include confidence intervals and sample-size warnings.
7. Keep provider health, broker connectivity, model readiness and internet access as separate probes.
8. Preserve Exness-only scope and the existing eight engines/six strategy families/timeframes. Do not add unverified brokers or unsupported daily/weekly/monthly frames.

## Known non-goals / cannot be cloned

- Competitor source code, logos, copy, private endpoints, customer data or licensed model weights.
- Competitor broker connectivity or paid services.
- Claims of profitability based on README backtests, synthetic candles or unaudited screenshots.
- Any live-trading enablement without the user's explicit approval.

## Confidence and gaps

- High confidence: Android navigation destinations and backend API surface observed directly in the repository source.
- Medium confidence: competitor feature patterns described in their public repository documentation; not independently reproduced in their running apps.
- Unknown: current live Blitz deployment, current production secrets, actual Exness account permissions, real provider reachability, and full Android runtime behavior. These require live environment checks and must not be inferred from GitHub source alone.
