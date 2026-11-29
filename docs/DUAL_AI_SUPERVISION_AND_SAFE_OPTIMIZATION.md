# Dual AI Supervision and Safe Demo Optimization

## Provider configuration
Set `OPENAI_API_KEY` and `GEMINI_API_KEY` as server-side Blitz secrets. Never place either key in the Android app, repository, logs, or issue reports. Optional model selectors are `OPENAI_SUPERVISOR_MODEL` (or `OPENAI_MODEL`) and `GEMINI_MODEL`.

## Current supervisor behavior
The scheduled supervisor calls OpenAI and Gemini independently using a sanitized operational snapshot. The snapshot includes the Demo-only closed-trade evidence journal and recent system, Demo, and Real operational events. Provider results are advisory and are journaled separately. The authenticated `POST /ai/supervisor/review` endpoint returns both results. `GET /ai/supervisor/status` reports configuration without exposing secrets.

## Account separation and safety
Only cost-inclusive, fully closed, attributed Demo deals are admitted to strategy-learning metrics. Real-account events may be included in read-only operational supervision, but Real outcomes are never used to tune strategies. Neither model can execute orders, change settings, enable Real trading, override deterministic risk gates, or approve a strategy for Real use.

## Optimization rollout
AI findings are recommendations, not validated parameter updates. A future optimizer must create versioned candidates, run walk-forward/out-of-sample tests, enforce hard risk constraints, compare against a frozen baseline, and support automatic rollback on Demo before any candidate can be considered for Real. No automatic Real promotion is permitted.
