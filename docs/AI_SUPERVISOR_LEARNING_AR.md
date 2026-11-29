# AI Supervisor & Demo Learning Journal — implementation notes

## What this layer does
- Adds an Arabic Android dashboard screen for supervisor status and Demo learning counts; it refreshes while visible.
- Extends the existing Android periodic WorkManager health probe to submit a best-effort read-only supervisor observation every 15 minutes when the admin token is available. Android may defer WorkManager; this is not real-time or guaranteed 24/7 monitoring.
- Stores supervisor events and strategy observations in a separate SQLite journal.
- Keeps Demo and Real records isolated.
- Treats all client-submitted observations as unverified, regardless of any client claim.
- Exposes an internal-only broker-verification ingestion function for a future Exness deal-to-strategy reconciler.
- Reports verified sample size, win rate, net PnL and profit factor.
- Never promotes a strategy automatically and never sends broker orders.

## Promotion gates
A strategy can only become a candidate for forward validation after at least 30 broker-verified closed trades, positive net PnL, win rate of at least 50%, and profit factor of at least 1.20. This is not sufficient for live approval: out-of-sample validation, execution-cost analysis, drawdown/risk validation, and explicit approval are still required.

## Deployment
Set `TSL_AI_JOURNAL_PATH` to a file on Blitz's durable mounted volume, or set `TSL_DATA_DIR` to that durable directory. Do not treat a successful SQLite write as proof of persistence. Set `TSL_JOURNAL_PERSISTENT=true` only after verifying the mount across a service restart.

The existing `OPENAI_API_KEY` remains server-side. No API key is added to Android or committed files.

## Current limitation
The Android dashboard and background observer are connected to the supervisor status/observation APIs. When OpenAI is configured, WorkManager also requests a sanitized LLM diagnostic review at most once per hour. The observer checks configuration, profile presence, engine catalog, unresolved requests and journal storage; it does not stream every market tick or inspect every model's internal tensors.

This first integration adds the journal and API surfaces. Automatic attribution of every closed Exness deal to the exact strategy/engine context still requires a trusted reconciler that correlates broker deal IDs, position IDs, client request IDs, and the decision-time strategy snapshot. Until that is implemented and verified, observations remain unverified and cannot be used to approve real trading.
