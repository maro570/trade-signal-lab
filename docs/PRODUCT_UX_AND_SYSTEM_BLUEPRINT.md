# Trade Signal Lab — Product UX and System Blueprint

Date: 2026-12-11

## Purpose

Evolve the existing Trade Signal Lab into a coherent, mobile-first trading research and supervised-execution workspace. This is an implementation blueprint for the existing Android + Python + Cloudflare + Exness system, not a replacement product or a promise that every capability is already live.

## Competitive product patterns reviewed

- TradingView mobile: watchlists, configurable price/indicator alerts, rich charts, replay/paper-trading workflows, and cross-device continuity. Reference: https://play.google.com/store/apps/details?id=com.tradingview.tradingviewapp
- MetaTrader 5 mobile: clear separation of quotes, charts, account/trade state, history, news, messages, and journal. Reference: https://www.metatrader5.com/en/terminal/help/mobile_trading
- cTrader mobile: account-scoped orders and positions, server-side protections, chart-based analysis, and executable risk/reward visualization. Reference: https://help.ctrader.com/ctrader-mobile/
- Capitalise.ai: plain-language strategy authoring, historical backtesting, real-time simulation, strategy monitoring, and notifications. Reference: https://support.capitalise.ai/en/articles/2164262-about-capitalise-ai

Use the workflow ideas, not copied branding or layouts.

## Product information architecture

Keep five primary bottom-navigation destinations on a phone; put secondary workspaces behind explicit in-page actions or the settings shortcut so the bottom bar does not become crowded.

1. **Overview** — selected Exness account, connection freshness, balance/equity when verified, monitoring state, seven-engine readiness, current pipeline stage, latest signal, and highest-priority alert.
2. **Trades** — pending human approvals, open positions, pending orders, closed deals, history, and execution/reconciliation details. Always label Demo or Real at the top of the screen and on each record.
3. **Performance** — strategy and engine evidence, cost-inclusive Demo outcomes, forecast accuracy, drawdown, expectancy, and learning proposal status. Never mix account modes in one metric.
4. **AI workspace** — local model readiness, memory guard, inference activity, provider availability, selected response path, chat, and a clear identity for which source produced each answer.
5. **Notifications** — severity filters, event details, timestamps, affected subsystem, suggested action, and explicit approve/reject controls only for eligible proposals.

Secondary workspaces:
- **Analysis history** is a dedicated route reachable from Performance and event deep links. It contains signal decisions, model/strategy consensus, evidence provenance, blockers, and risk-gate results.
- **Settings** contains backend/Cloudflare connection, separate Exness Demo and Real profiles, provider credentials, local model diagnostics, risk policy visibility, notification preferences, and signed app update controls.
- **Engine and strategy controls** are grouped under Performance/Research, with revision history and rollback.

## Screen acceptance criteria

### Overview
- Compact header: connection state, last successful check, selected account mode, and refresh action.
- Account summary must show unavailable values as unavailable, never as zero.
- Pipeline progress uses named stages: backend → Exness data → candles validated → seven engines → six strategies → fusion/risk gates → proposal or WAIT.
- Progress is indeterminate while work is running; completed stages are not inferred from mere service reachability.
- One primary action at a time. Demo monitoring is distinct from order approval; Real remains disabled until a separate explicit authorization flow.

### Analysis
- Dedicated page with instrument and allowed timeframe selector (1m, 5m, 15m, 30m, 1h, 4h only).
- Display candle freshness, validated candle count, and the exact engines/strategies that responded.
- Show EMA 9/21/50, RSI 14, ATR 14 and only confirmed regular bullish/bearish divergence from the same completed Exness candles; mark warm-up values unavailable rather than zero.
- Use the official Exness API as the market-data source. Do not add MediaProjection/OCR chart scraping as a parallel source when account-authorized candle data is available.
- Seven-engine ensemble requires all seven engines and 512 validated closed candles. Any missing/failed engine means WAIT.
- Show direction, rule confluence, disagreement, and reasons. Do not label raw scores as probabilities.
- Separate market-data errors from empty trade history; no closed Demo deals is a normal empty state, not a critical failure.

### Trades
- Keep open positions, pending orders, closed deals, and approvals in distinct tabs or sections.
- Every trade record carries account mode, broker identifier, volume, entry/exit, SL/TP, commission, fees, swap, and net P&L when supplied by Exness.
- Never estimate missing transaction costs as zero.
- The app cannot imply an order was sent until the broker confirms it.

### Performance and learning
- Demo and Real filters must be explicit and mutually exclusive.
- Only fully reconciled, cost-inclusive closed Demo trades can contribute to strategy learning.
- Real is monitoring/reconciliation only; Real outcomes never enter Demo learning.
- Each proposal shows current value, proposed value, revision, sample size, time window, cohorts, costs, blockers, expected impact, and rollback path.
- Approve/reject is an explicit user action. No provider or local model can approve or apply a proposal.
- Forecast accuracy is a separate evidence stream from trade P&L; do not conflate model price forecasts with profitable trade outcomes.

### AI workspace
- The local llama.cpp runtime is the primary server-side coordinator.
- Gemini, Groq, Cloudflare, and Z.AI are advisory/fallback sources only.
- Identify the responding source, latency, and failure/fallback state for each response.
- A provider key being configured is not proof that its endpoint is reachable.
- Chat tools are read-only unless a separate authenticated approval endpoint is invoked by the user.
- No secrets, full account identifiers, or private key material appear in chat transcripts or logs.

### Settings and updates
- Separate Demo and Real gateway/account configuration; never silently reuse one account's credentials for the other.
- Explain that the backend URL, Exness gateway, and provider credentials are different settings.
- Risk limits are visible but cannot be silently relaxed: max 0.01 lot, one open trade, three daily requests, 2% daily loss, mandatory SL/TP, manual approval on.
- Update flow verifies version, SHA-256, package ID, and signing-certificate continuity before invoking Android's installer.
- A debug APK is not an in-place release update. Release signing must use the original protected key.

## Visual system

- Base: deep navy/near-black surfaces; emerald for verified healthy/approved states; amber for pending/warning; red only for actual failures or blocked actions.
- Use a compact app bar, consistent 16–20 dp card radii, 8/12/16 dp spacing rhythm, and readable Arabic-first typography.
- Prioritize numeric metrics and short explanations. Put long diagnostic payloads behind expandable details.
- Use small status labels and consistent icons; avoid oversized hero titles and repeated explanatory paragraphs.
- Use accessible contrast, minimum touch targets, clear focus/disabled states, and RTL-safe row ordering.
- Charts must label units, timeframe, account mode, and data source. Missing data is shown as a gap, not a fabricated zero.

## Shared data contract

Every market or account-derived UI component should preserve, where available:
- `account_mode`: demo | real | unknown
- `source`: broker_verified | derived | caller_supplied | synthetic
- `observed_at` and last-successful-fetch time
- `symbol`, `timeframe`, candle count, and closed-candle validation
- per-engine and per-strategy status/reason
- `revision` and proposal identifier for configuration changes

Unknown provenance is not treated as Demo. A successful Cloudflare edge health probe does not prove the upstream Exness application is healthy.

## System integration boundaries

- Exness is the only broker integration in scope.
- Preserve exactly eight approved engines: chronos_bolt_tiny, chronos_2, granite_ttm_r2, kronos_mini, toto_2_22m, toto_2_4m, tirex, flowstate_r1. sundial_base_128m is excluded: it cannot produce a valid forecast from real candles at any memory headroom.
- Preserve exactly six strategy families: bollinger_rsi_mean_reversion, donchian_atr_breakout, ema_directional_efficiency_trend, liquidity_sweep_reversal, macd_roc_momentum, volatility_expansion.
- Keep inference sequential and CPU-isolated within the existing memory budget; do not download or load additional large models without measured headroom.
- Keep model weights, journals, research databases, reports, and user data on durable storage.
- No automatic Real trading, no automatic setting changes, no bypass of broker/risk gates.

## Delivery sequence and definition of done

1. **Reliability baseline** — backend tests, Android unit tests/lint, Cloudflare Worker checks, schema/migration review, and passing GitHub Actions validation.
2. **Navigation and screen correctness** — every declared route has a real destination, deep links open the right screen, and back navigation behaves predictably.
3. **Workflow UX** — staged progress, source/provenance labels, dedicated analysis history, empty/error/loading states, and proposal review.
4. **Data correctness** — Demo/Real isolation tests, broker reconciliation tests, stale-data handling, and no false success indicators.
5. **Visual polish and accessibility** — RTL review, small-screen layouts, contrast, touch targets, and screenshot-based regression checks.
6. **Release** — signed release build with the original signing key, install/update verification, and a Demo-only smoke test.

A phase is complete only when its tests and observed runtime behavior support the claim. A successful APK compile alone does not prove broker connectivity, local inference readiness, or trading correctness.
