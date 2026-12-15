# Public project benchmark — Trade Signal Lab

Reviewed 15 December 2026 using public repository documentation and Exness public API information. This is a product-pattern comparison, not a claim that these projects were installed or run.

| Project | Useful pattern | What not to import blindly |
|---|---|---|
| NautilusTrader | Event-driven execution model; same strategy implementation in backtest and live; portfolio/risk primitives | It is not an Exness integration by itself; its full engine is heavier than the current constrained host |
| Freqtrade | Dry-run, strategy evaluation, hyperparameter search, FreqAI, performance reporting | Crypto-first exchange model and GPL-3.0 license; do not copy code without a license review |
| Trading-Signal-Server | Multi-model voting, quant forecast hooks, signal history, dashboard and backtesting | Crypto-oriented feeds and LLM dependence; preserve TSL's provider/local coordinator separation |
| Trading AI | Regime-aware indicators, multi-timeframe confirmation, confidence and self-scoring | Public README claims do not prove predictive edge; reproduce evaluation independently |
| Infinity Signal | Family-weighted scoring, regime labels, no forced trade, indicator breakdown | It is a signal dashboard, not a broker execution system |
| FX Signal Desk | Strategy-family confluence, higher-timeframe plan controlling lower-timeframe entry | ICT/SMC overlays are optional research, not a reason to expand the six approved strategy families automatically |
| Forex Trading Bot | Session/news context, risk gates, separate learning loop and trade journal | OANDA + Claude + hosted assumptions do not match Exness + current free/local constraints |
| Forex Research | No-lookahead, walk-forward, out-of-sample, bootstrap confidence intervals and ablation | Synthetic default data is plumbing-only; no performance conclusion from synthetic runs |
| Exness Python SDK | Typed schemas, Decimal precision, cursor pagination, structured errors, bounded timeouts | Unofficial, read-only, alpha and not verified against a live account; use as a contract checklist only |

## Prioritized changes for TSL

1. **Evidence discipline:** record candle freshness, source identity, engine revision and input hash; fail closed when any engine is missing or mismatched.
2. **Confluence discipline:** count one vote per strategy family; display disagreement and WAIT clearly; higher timeframe is a constraint, not a cosmetic label.
3. **Research integrity:** add walk-forward/out-of-sample replay, no-lookahead checks, confidence intervals, minimum sample rules and explicit synthetic-data labels.
4. **Account separation:** store and score Demo and Real evidence independently; include commissions/swaps/fees in net results when supplied.
5. **Risk gates:** enforce the same limits on the server regardless of Android UI; no approval token or provider response may bypass them.
6. **Operational UX:** independent health states, last-success timestamps, stale-data warnings, empty-history normal state and bounded retry details.
7. **Resource budget:** do not adopt a large all-in-one engine or additional local model on the current low-memory host before measuring peak RAM/CPU and persistence impact.


## Android app benchmark (public Google Play listings)

| App | Publicly described capabilities | Reusable product pattern | TSL decision |
|---|---|---|---|
| TradeLens: AI Chart Analysis (`com.forex.chart.analysis.ai`) | Visual chart scan, pattern and support/resistance recognition, structured analysis, smart notifications; no broker connection in its listing | Simple result hierarchy, notification UX, explainable visual feedback | Do not adopt camera/screenshot ingestion; TSL must use structured Exness candles and its eight-engine provenance |
| Forex AI - Trading Signals | Chart analysis with trend, levels, entry/SL/TP, confidence, counter-trade view, live price notifications and multi-style preferences | Confidence explanation, watchlist notifications, scenario comparison | Only show confidence as calibrated evidence, not probability; alerts must be sourced from Exness and independently health-checked |
| Chart AI - Trading Analysis (DL Infosoft) | Separate Full Analysis and Trading Signal modes, chart history, live charts and AI chat tied to analysis | Distinct deep-analysis vs concise-signal views; contextual AI conversation | Use the pattern: concise signal card plus expandable evidence; no image upload requirement |
| Chart AI (Viksva) | Signal levels, risk/lot calculator, trade journal, expectancy and profit-factor metrics | A compact trade journal and risk/performance summaries | Adopt only net, verified account-scoped metrics; avoid marketing win-rate claims |
| AI Chart Analyzer: Trade Scan | Live charts, structured bias/levels/patterns and chat attached to saved analyses | Keep chat context attached to a specific analysis | Tie AI chat to a persisted signal/analysis ID and show the account mode and data timestamp |

These are listing-level observations, not hands-on app tests. Store descriptions and third-party install/rating estimates can be stale or developer-supplied; they are not evidence of signal accuracy or profitability.

## Additional Forex-engineering reference

- [AlphaFX trading system](https://github.com/amin-sharifi-github/alphafx-trading-system): a small OANDA v20-based research system with multi-timeframe signals, GMM regime detection, Kelly risk management, Monte Carlo and walk-forward analysis. TSL reuses only the research/risk-measurement ideas; its OANDA adapter and position-sizing policy are not imported because TSL is Exness-only and has fixed server-side risk limits.

### Direct links
- TradeLens: https://play.google.com/store/apps/details?id=com.forex.chart.analysis.ai
- Forex AI: https://play.google.com/store/apps/details?id=com.aination.forexai
- Chart AI (DL Infosoft): https://play.google.com/store/apps/details?id=com.dlchartai.analyze
- Chart AI (Viksva): https://play.google.com/store/apps/details?id=com.viksva.chartanalysis
- AI Chart Analyzer: https://play.google.com/store/apps/details?id=com.aichartanalyzer.app

## License and attribution notes

- Replica skill pack: MIT according to its public README. The methodology is used as a checklist; no Replica code is copied into runtime.
- Freqtrade: GPL-3.0 as documented in its public project information; no code imported.
- NautilusTrader: LGPL family license; check exact version/license before any code dependency.
- Every other repository must be checked at its own LICENSE file before code reuse. This benchmark currently borrows only high-level product ideas and links to sources.

## Sources

- Exness API overview: https://get.exness.help/hc/en-us/articles/27866287512476-Exness-API
- NautilusTrader: https://github.com/nautechsystems/nautilus_trader
- Freqtrade: https://github.com/freqtrade/freqtrade
- Trading-Signal-Server: https://github.com/haidarali0/Trading-Signal-Server
- Trading AI: https://github.com/ralitabi/Trading-AI
- Infinity Signal: https://github.com/ModernOps888/infinity-signal
- Forex Trading Bot: https://github.com/Abdrakib/forex-trading-bot
- FX Signal Desk: https://github.com/luciferalive/FX-Signal-Desk
- Forex Research: https://github.com/st3fansrb/forex-research
- Exness Python SDK (unofficial): https://github.com/angru/exness-python
- Replica skill pack (methodology): https://github.com/Jakeschincariol/replica-skill


## Additional source decisions from the user's project links

- [Hindsight / Vectorize](https://github.com/vectorize-io/hindsight) (MIT): use the retain/recall/reflect design for durable operational memory, but keep it inside the existing account-scoped SQLite stores. A separate Hindsight/Postgres service is not appropriate for the current low-memory Blitz host.
- [Orca](https://github.com/stablyai/orca) (MIT): evaluated as an agent IDE and remote work orchestrator, but excluded after the user explicitly dismissed it. Do not install it in the trading app.
- [TradeLens](https://play.google.com/store/apps/details?id=com.forex.chart.analysis.ai): use concise structured analysis and explainable zones as UI inspiration only. No screenshot, OCR, camera or image-upload flow; the Android app remains a control/monitoring UI.
- [Replica skills](https://github.com/Jakeschincariol/replica-skill) (MIT): use its recon → architecture → design → build → test → diff sequence. The skill pack itself is a Claude workflow, not a trading engine or a connected MCP tool.

Hindsight's current project is at https://github.com/hindsightai/hindsight; the project remains MIT licensed under the Vectorize maintainer. Its three operations are retain, recall and reflect. TSL adopts these as conceptual operations over structured, account-scoped SQLite records, not as a new external runtime.
