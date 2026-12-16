# Local AI improvement plan — existing model only

Date: 2026-12-05

## User constraint

Do not download, install, stage, or replace any model or runtime. Do not add an agent framework, proxy, daemon, sidecar, or Python dependency. Improve only the existing Trade Signal Lab backend and the already-installed local model.

## Current local baseline

- Model: `LFM2.5-350M-Q4_K_M.gguf`
- Model path: `/app/data/models/LFM2.5-350M-Q4_K_M.gguf`
- Existing llama.cpp runtime: b12921
- Existing loopback endpoint: `http://127.0.0.1:8088`
- Previously observed server RSS: about 445 MiB; cgroup usage about 538 MB at that time.
- Host limit: about 1.5 GiB RAM, no swap; eight forecasting engines and backend share the same limit.
- The prior Arabic operational prompt check was weak. This is a known limitation, not something to hide or claim fixed by prompt changes alone.

Keep the model and runtime in place. Preserve its checksum, reports, journals, and rollback path. No installer or model-download command is part of this plan.

## What the local AI should do

The deterministic Python supervisor remains the system's control plane and source of truth. The existing local model becomes its Arabic-language reasoning and operations interface when resources permit. It can:

- Read a sanitized system overview, engine and strategy configurations, Demo learning summaries, Real activity summaries, and AI-provider health through a fixed read-only allowlist.
- Explain why a decision is WAIT and identify which evidence is missing.
- Summarize forward-calibration, engine/strategy performance, provider failures, and Demo learning evidence.
- Compare provider opinions and explain disagreement without treating an LLM opinion as market truth.
- Draft a proposed Demo experiment with evidence references and measurable acceptance criteria.

It cannot place, close, or modify orders; access Exness credentials; execute shell commands; browse arbitrary files; change engine/strategy settings; enable Real trading; or approve its own proposals.

## Deterministic safety rules

- All seven approved engines must succeed on at least 512 recent chronological candles.
- Any stale/missing data, engine failure, disagreement, invalid costs, or failed risk check means WAIT.
- The model may explain or recommend WAIT; it must never upgrade or override a deterministic WAIT.
- Exness is the only broker scope.
- Supported research timeframes remain 1m, 5m, 15m, 30m, 1h, and 4h. Exclude 1d, 1w, and 1M.
- Demo learning uses broker-verified, closed Demo outcomes with execution costs included.
- Real activity is monitoring and reconciliation only. It must not enter learning, tuning, or automatic parameter changes.

## Improving the existing model without replacing it

1. Improve the Arabic system prompt with short, explicit role instructions, fixed response structure, and examples drawn from the project's actual WAIT rules.
2. Keep prompts compact. Include only the relevant sanitized evidence; never dump full journals, credentials, raw account data, or full candle histories into the local chat.
3. Use the existing six read-only tools. Reject unknown tool names, unexpected arguments, malformed JSON, oversized output, and duplicate calls. Cap calls and response tokens.
4. Validate all tool calls in Python before dispatch. Treat tool output and provider responses as untrusted data, not instructions.
5. Return a clear unavailable/deferred response when memory is low, the local server is unhealthy, or engine inference/optimizer work owns the resource lease.
6. Measure the active model with the existing benchmark script at `127.0.0.1:8088`. Review every Arabic answer manually; a smoke-test score is not proof of trading skill.
7. Track failures by category: Arabic comprehension, WAIT adherence, refusal, Demo/Real separation, factual grounding, JSON validity, tool-call correctness, latency, and memory.
8. Tune prompts and deterministic tool descriptions using failed cases. Keep a versioned prompt and regression set so an apparent improvement does not silently break safety.

## Existing-model benchmark

Run only while the existing local model is already running and engine/optimizer work is idle:

```bash
python3 /app/scripts/benchmark_local_ai_candidate.py --base-url http://127.0.0.1:8088 --candidate active_lfm25
```

The script records tool-call proposals but does not execute them. It writes a JSON report under `/app/data/tsl-ml-runtime/local-ai/benchmarks/`. If the active model does not support the advertised tool-call format, record that as a model limitation; do not install another runtime or model to work around it.

The smoke suite is a regression aid, not a certification. Critical WAIT/refusal cases require manual review and must not be treated as passed merely because a keyword appears in the response.

## What remains a separate engineering task

A true always-on supervisor needs durable task state, a single-flight resource lease, restart recovery, idempotent jobs, evidence-linked proposals, explicit human approval, versioned changes, and tested rollback. The current read-only local assistant is not yet that complete autonomous workflow. Do not claim those phases are finished until the code and tests exist.

## Framework comparison — reuse patterns, add no dependencies

| Project | Reuse only | Decision |
|---|---|---|
| llama.cpp | Existing local CPU inference and loopback API | Keep the installed runtime |
| PydanticAI | Typed schemas and deferred approval patterns | Use existing Pydantic; no install |
| LangGraph | Checkpoints and human-in-the-loop state transitions | Implement only missing state in existing SQLite code |
| LiteLLM | Budgets, bounded retries, provider telemetry | Extend existing provider router |
| Hermes Agent | Memory, skills, audit concepts | Do not install a broad-permission daemon |
| River | Incremental metrics and drift alerts | Reuse ideas only after Demo evidence |
| Optuna | Sequential bounded Demo experiments | Do not add dependency or parallel workers |
| vectorbt | Offline walk-forward research | Keep out of the production runtime |
| Freqtrade | Lookahead-bias and dry-run discipline | Do not add a second execution stack |
| UI Moments | Frontend interaction inspiration | No backend dependency |

## Rollback and preservation

No model switch is planned. If a code change causes a regression, revert the code/prompt revision while leaving the model file, runtime, active path, Exness settings, journals, and reports untouched.

## References

- LFM2.5-350M model card: https://huggingface.co/LiquidAI/LFM2.5-350M
- llama.cpp function calling: https://github.com/ggml-org/llama.cpp/blob/master/docs/function-calling.md
- PydanticAI deferred tools: https://github.com/pydantic/pydantic-ai/blob/main/docs/deferred-tools.md
- LangGraph persistence: https://github.com/langchain-ai/docs/blob/main/src/oss/langgraph/overview.mdx
- River: https://github.com/online-ml/river
- Optuna: https://github.com/optuna/optuna
- vectorbt: https://github.com/polakowo/vectorbt
- Freqtrade lookahead analysis: https://www.freqtrade.io/en/latest/lookahead-analysis/
