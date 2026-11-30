# AI Supervision and Safe Demo Optimization

## Provider configuration

The active advisory providers are Gemini, GroqCloud, Cloudflare Workers AI, and Z.AI. Z.AI uses the `ZAI_API_KEY` server secret and the `glm-4.7-flash` model. Keep all provider credentials in Blitz Environment or another backend-only secret store; never place keys in the Android app, repository, logs, or issue reports.

## Supervisor behavior

The scheduled supervisor routes a sanitized operational snapshot through the shared quota-aware provider router. It uses one provider at a time and falls back to another eligible provider when the selected provider is rate-limited, unavailable, or over its configured local quota. Provider results are advisory and are journaled separately. The authenticated `POST /ai/supervisor/review` endpoint returns the attempts and selected provider. `GET /ai/supervisor/status` reports configuration without exposing secrets.

## Account separation and safety

Only cost-inclusive, fully closed, attributed Demo deals are admitted to strategy-learning metrics. Real-account events may be included in read-only operational supervision, but Real outcomes are never used to tune strategies. No model can execute orders, change settings, enable Real trading, override deterministic risk gates, or approve a strategy for Real use.

## Optimization rollout

AI findings are recommendations, not validated parameter updates. A future optimizer must create versioned candidates, run walk-forward/out-of-sample tests, enforce hard risk constraints, compare against a frozen baseline, and support automatic rollback on Demo before any candidate can be considered for Real. No automatic Real promotion is permitted.
