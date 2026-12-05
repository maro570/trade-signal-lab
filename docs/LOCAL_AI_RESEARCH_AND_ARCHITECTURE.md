# Trade Signal Lab — Research-backed Local AI Supervisor Plan

Date: 2026-12-05. Fixed host budget: ~1.5 GiB cgroup RAM, no swap. No RAM upgrade until profitability.

## Decision

Use a deterministic Python supervisor as the always-on brain and an intermittent local LLM as its Arabic reasoning/interface layer. The model is not the source of truth, risk engine, or trade executor. Heavy reasoning is delegated to the existing quota-aware provider router. The LLM may summarize, explain evidence, classify disagreements, and draft Demo experiment proposals; deterministic services validate and control all actions.

## Prior projects reviewed

- llama.cpp (https://github.com/ggml-org/llama.cpp): KEEP. CPU/quantized runtime and loopback OpenAI-compatible server fit this host. Keep --jinja only with a verified tool-use template; validate every tool call in Python.
- Current LFM2.5-350M-Q4_K_M: KEEP temporarily and do not delete. Prior prompt checks showed weak Arabic/operational reasoning; smoke-test fallback only, not a qualified supervisor brain.
- Qwen3-0.6B GGUF (https://huggingface.co/ggml-org/Qwen3-0.6B-GGUF): candidate for offline A/B testing only. Q4 file is roughly 429 MB; multilingual/tool-use claims do not prove reliable tool execution.
- iromu Qwen3-0.6B-tools GGUF (https://huggingface.co/iromu/Qwen3-0.6B-tools-GGUF): interesting specialized candidate, but published held-out exact-argument rates are only 18% for Q4_K_M (9/50) and 44% for Q5_K_M (22/50). Not safe for autonomous control.
- Qwen3.5 4B/9B: reject for this host's current RAM. Do not download.
- Hermes Agent (https://github.com/NousResearch/hermes-agent): borrow skill/memory/scheduling/audit concepts only. Do not install full daemon; broad terminal/browser tools and subagents are inappropriate beside broker integration.
- FortyTwo Engine (https://engine.fortytwo.network/): optional external reviewer only after explicit key and privacy policy. Its free tier says prompts/responses may be used to improve services; send no credentials or confidential account/journal data.
- DeepSeek API (https://api-docs.deepseek.com/): optional paid reviewer only with explicit opt-in and a hard spend ceiling. Current API supports tool calls/JSON; never assume free.
- Gemini, Groq, Cloudflare Workers AI, Z.AI: keep as the existing provider candidates, subject to quota and data policy. TokenRouter remains removed after the reported 403. OpenAI and Anthropic remain excluded.
- UI Moments: correct project is https://github.com/guanmo-ai/ui-moments and https://guanmo-ai.github.io/ui-moments/. Use as front-end inspiration only; extract individual controls and check third-party licenses, not a runtime dependency.

## New projects evaluated

- PydanticAI (https://github.com/pydantic/pydantic-ai): borrow typed schemas, deferred tool calls, and human approval patterns. Do not add framework dependency yet; current FastAPI/Pydantic is enough.
- LangGraph (https://github.com/langchain-ai/langgraph): borrow state-machine workflows, checkpoints, resumability, and human-in-the-loop patterns. Implement a small SQLite-backed state machine first instead of running LangGraph service.
- LiteLLM (https://github.com/BerriAI/litellm): borrow provider failover, retry ceilings, budgets, and telemetry. Do not deploy a second proxy; extend the existing ai_provider_router.py.
- River (https://github.com/online-ml/river): borrow incremental metrics and drift detection later. Shadow metrics first; never let online learning directly edit production weights.
- Optuna (https://github.com/optuna/optuna): useful for bounded sequential Demo hyperparameter trials and pruning. No parallel workers on this host; check current optimizer before adding dependency.
- vectorbt (https://github.com/polakowo/vectorbt): useful offline research, walk-forward, fees/drawdown and signal analysis; do not add its numerical stack to live server without measured memory test.
- Freqtrade (https://github.com/freqtrade/freqtrade): borrow lookahead-bias checks and dry-run discipline; do not add a second execution stack or replace Exness.

## Architecture

1. Always-on deterministic control plane: Python + SQLite on /app/data. Persist events, task queue, experiment runs, proposals, approvals, revisions, checkpoints and rollback records.
2. Single-flight resource lease: never overlap local LLM, eight-engine inference and optimizer jobs unless measured memory proves safe. Run one heavy task at a time; stop/defer when memory guard fails.
3. Local LLM: intermittent, loopback only, one request at a time, short context/output, strict tool allowlist, JSON schema validation, output caps, timeouts, and no arbitrary shell/files/secrets/broker APIs.
4. Provider council: task-specific routing, not broadcast to every provider. Normalize provider answers into direction/confidence/evidence/invalidations/timestamp/provider/model/usage. Use one independent reviewer only for high-impact disagreements and only within quota.
5. Demo learning: use closed Demo trades only. Join each outcome to the exact decision snapshot, engine/strategy revisions, symbol, timeframe, timestamp, fees/spread/slippage and provider advice available at decision time.
6. Candidate workflow: propose -> deterministic validation -> chronological walk-forward/out-of-sample test -> compare to unchanged baseline -> explicit user approval -> Demo promotion -> versioned rollback. No direct writes from model output.
7. Real account: monitoring/reconciliation only. Never train or auto-adjust from Real results; never auto-execute or modify Real risk.
8. Deterministic trade gate: all eight engines must succeed with at least 512 candles; stale/missing/conflicting/invalid data, risk failure or any engine failure means WAIT. AI consensus cannot override WAIT.

## Resource and model policy

- Keep current LFM model until a replacement wins a reproducible A/B test and rollback is verified.
- Benchmark only one candidate at a time, during idle periods. Measure Arabic correctness, factuality, JSON validity, exact tool arguments, latency, peak RSS, cgroup headroom and effect on engine readiness.
- The current 900 MiB headroom guard is admission control, not a guarantee. Run local LLM only when engine inference is idle; otherwise return deferred/unavailable rather than risking OOM.
- No Hermes daemon, LangGraph server, LiteLLM proxy, Docker sidecars, parallel Optuna workers, or multiple model servers.
- Preserve /app/data, weights, reports, journals and SQLite data. No deletion before validated replacement.

## Build phases and gates

Phase 0: finish PR CI and review imports/signatures, security, local fallback, and mocked tool calls. Keep PR draft; do not merge/deploy yet.
Phase 1: SQLite supervisor ledger, durable single-flight queue, task checkpoints, crash recovery, idempotency and memory admission.
Phase 2: Demo-only outcome joins, per-engine/per-strategy scorecards, provider disagreement metrics, sequential experiment runner, sample-size/fees/slippage/drawdown/leakage gates.
Phase 3: local model A/B benchmark and structured proposal generation with evidence IDs. Promote candidate model only if it improves measured task accuracy and fits RAM.
Phase 4: Arabic dark navy/black + emerald dashboard/widget with status, last task, model/provider health, pending proposals and WAIT reason. Approval notification opens proposal details; never executes a trade.
Phase 5: Real monitoring only; reconcile fills, fees, slippage and operational errors without learning or automatic edits.

## Mandatory tests before enabling

- Eight-engine success/failure/stale/<512/conflict paths; six strategy toggles/weights/revisions/rollback.
- Closed Demo-only training data; open/pending/Real rows excluded; chronological splits and lookahead checks.
- Provider timeout/429/5xx/quota exhaustion, bounded retries, no paid fallback without opt-in, no secret leakage.
- Tool injection, unknown tool, malformed JSON, wrong args, oversized output, duplicate call, tool-call limit and tool exception.
- cgroup v1/v2, unknown memory fail-closed, 900 MiB boundary, mutual exclusion, restart/OOM recovery.
- Persistence after restart at every workflow state, duplicate task/promotion idempotency, exact rollback.
- Prove no AI output can reach Exness order submission or Real risk/config mutation.

## Sources

- llama.cpp function calling: https://github.com/ggml-org/llama.cpp/blob/master/docs/function-calling.md
- Qwen3 llama.cpp guide: https://github.com/QwenLM/Qwen3/blob/main/docs/source/run_locally/llama.cpp.md
- Qwen3-0.6B GGUF: https://huggingface.co/ggml-org/Qwen3-0.6B-GGUF
- Qwen3-0.6B tools validation: https://huggingface.co/iromu/Qwen3-0.6B-tools-GGUF
- PydanticAI deferred tools: https://github.com/pydantic/pydantic-ai/blob/main/docs/deferred-tools.md
- LangGraph overview/persistence: https://github.com/langchain-ai/docs/blob/main/src/oss/langgraph/overview.mdx
- LiteLLM reliability/budgets: https://docs.litellm.ai/docs/proxy/reliability
- River: https://github.com/online-ml/river
- Optuna: https://github.com/optuna/optuna
- vectorbt: https://github.com/polakowo/vectorbt
- Freqtrade lookahead analysis: https://www.freqtrade.io/en/latest/lookahead-analysis/
- Hermes Agent: https://github.com/NousResearch/hermes-agent
- FortyTwo: https://engine.fortytwo.network/
- DeepSeek API: https://api-docs.deepseek.com/
- UI Moments: https://github.com/guanmo-ai/ui-moments