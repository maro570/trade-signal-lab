# Integration decisions — external projects reviewed

Updated 15 December 2026. The goal is to reuse product and engineering patterns, not combine entire trading engines or copy proprietary assets/code.

## User-supplied projects and apps

| Project | What it offers | Decision for TSL | Reason / boundary |
|---|---|---|---|
| [Hindsight / Vectorize](https://github.com/vectorize-io/hindsight) (by Vectorize) | Long-term agent memory with retain, recall and reflect; MIT licensed | **Adopt the pattern, not the service** | Preserve durable event journal + SQLite account-scoped stores. Recall only permission-filtered evidence; AI summaries remain advisory. Do not add a separate Postgres + memory server to the constrained Blitz instance. |
| [TradeLens](https://play.google.com/store/apps/details?id=com.forex.chart.analysis.ai) | Visual pattern and support/resistance analysis; no broker execution | **Adopt selected result UX only** | User explicitly wants a phone UI, not screenshots or uploads. Use structured Exness candles; no camera, OCR or image ingestion in the mobile workflow. |
| [Replica skill pack](https://github.com/Jakeschincariol/replica-skill) | Eleven MIT-licensed workflows: recon, architecture, design, build, backend, test, diff, entrepreneur, brand, launch, deploy | **Use the workflow** | The replica folder contains recon, source inventory, feature matrix, benchmark and parity report. No competitor code/assets/copy/private endpoints are copied. |
| [Orca](https://github.com/stablyai/orca) | Agent IDE/orchestrator with worktrees, parallel agents and mobile companion | **Do not integrate** | The user later explicitly dismissed Orca. It is a developer workstation, not a trading runtime; do not add it to Blitz or the Android APK. |

## Other trading projects evaluated as engineering references

| Project | Useful idea | Decision |
|---|---|---|
| [Freqtrade](https://github.com/freqtrade/freqtrade) | Dry-run, historical replay, backtesting, hyperparameter evaluation and performance reports | Reuse test methodology only. Crypto-exchange focused and GPL-3.0; no code import and no change from Exness. |
| [NautilusTrader](https://github.com/nautechsystems/nautilus_trader) | Event-driven architecture and shared strategy model across simulation and live execution | Reuse event contracts and deterministic replay concepts. Do not embed its Rust engine now: current backend is Python 3.12, host memory is constrained, and a tested Exness adapter is not part of this repository. Current v2 metadata requires Python 3.13+ and is LGPL-3.0-only. |
| [Trading-Signal-Server](https://github.com/haidarali0/Trading-Signal-Server) | Multi-model voting, forecast hooks and signal history | Reuse per-provider attribution and explainable consensus; do not add another model fleet or duplicate the eight TSL engines. |
| [Trading AI](https://github.com/ralitabi/Trading-AI) | Regime-aware features and forecast self-scoring | Research hypotheses only; no confidence/profitability claim without TSL out-of-sample calibration. |
| [Infinity Signal](https://github.com/ModernOps888/infinity-signal) | Confluence score, regime and visible no-trade state | Keep visible WAIT/no-edge state and explain evidence disagreement. |
| [FX Signal Desk](https://github.com/luciferalive/FX-Signal-Desk) | Strategy-family confluence and higher-timeframe authority | Count one vote per independent family; lower frames refine entries but cannot reverse the higher-frame plan. |
| [Forex Research](https://github.com/st3fansrb/forex-research) | Walk-forward, no-lookahead, bootstrap confidence intervals and ablation | Add these to research validation before model/strategy tuning. |
| [AlphaFX](https://github.com/amin-sharifi-github/alphafx-trading-system) | Multi-timeframe forex signals, GMM regime detection, Kelly risk, Monte Carlo and walk-forward analysis; uses OANDA v20 | Reuse research and risk-measurement ideas only. Do not import OANDA adapter or Kelly sizing into TSL's fixed Exness risk caps. |
| [Forex Trading Bot](https://github.com/Abdrakib/forex-trading-bot) | Session/news context, risk gates and journaling | Session/news filters deferred until a reliable source, freshness and fail-safe rules are defined. |
| [Exness Python SDK](https://github.com/angru/exness-python) | Typed request/response contracts and structured broker errors | Unofficial reference only; official Exness docs and TSL's tested adapter remain authoritative. |

## Architecture decisions

1. One broker: Exness only. Demo and Real have separate encrypted profiles, history ledgers, account configuration, approval state and learning evidence.
2. One primary engine fleet: exactly eight configured forecasting engines and six approved strategy families. No parallel Freqtrade/Nautilus engine.
3. One data contract: source, account mode, instrument, timeframe, candle count, freshness, model/config revision, input hash and completion time accompany every engine result.
4. One fail-closed fusion: all required engine outputs and matching metadata must be present. Missing, stale or contradictory evidence produces WAIT.
5. One persistent local coordinator: keep llama.cpp server-side; no model weights or local inference runtime in Android.
6. Memory: retain structured events/proposals/observations; recall only account-scoped, permission-filtered evidence; reflect via advisory AI summaries. Recalled prose never overrides risk gates or broker facts.
7. Storage: keep SQLite on verified persistent /app/data. Do not add Postgres/Hindsight server or vector DB without measured capacity and backup plan.
8. Execution: manual approval remains default. Real execution and unattended Real remain disabled until explicit user approval and verified deployment.
9. Android: monitoring/control interface only. No chart screenshot/OCR/image ingestion and no second local trading engine.
10. Delivery: commit to main as requested; backend, research and Android checks are separate gates. GitHub success is not proof of Blitz deployment.

## Implemented evidence in repository

- Eight-engine source metadata and fail-closed fusion are present.
- Demo and Real history ledgers are separate; tests cover distinct database files, account-attributed forecasts, separate strategy/engine configs and proposal lists.
- Account switching waits for the active cycle and preserves per-account progress.
- Approval workflow tests prove workflow approval does not send broker orders.
- Six timeframe authority tests cover 1m/5m/15m/30m/1h/4h.
- This review adds a normal empty-Demo-history state and regression tests; the new CI run must pass before this row is marked verified.

## Deliberately not integrated

- Orca agent IDE/runtime.
- Freqtrade or NautilusTrader as an additional production trading engine.
- Hindsight standalone server/Postgres/vector store on the constrained Blitz host.
- TradeLens screenshot/OCR/camera flows.
- New brokers, extra model engines, unsupported timeframes, or automatic Real execution.
