# Local AI model selection — Trade Signal Lab

Date: 2026-12-05
Host budget: approximately 1.5 GiB cgroup RAM, no swap. The backend and eight forecasting engines share this limit.

## Executive decision

Do not delete LFM2.5-350M. Keep it as the known baseline and rollback target.

Prepare two small candidates in a separate directory, without changing the active model:
1. Qwen3.5-0.8B Q4_K_M — first A/B candidate. Approximately 542 MB. llama.cpp's qwen35 architecture support predates the installed b12921 runtime, and the GGUF card says the MTP layer requires b9180+, so b12921 is new enough. The GGUF is a third-party conversion, not an official Qwen GGUF. It has no verified Arabic task score or strong published agent/tool benchmark; test it rather than assume it wins.
2. Qwen3-0.6B Q4_K_M — second A/B candidate and lower-risk memory baseline. Approximately 484 MB. The base model is multilingual (100+ languages per Qwen card) and the GGUF is compatible with llama.cpp. Specialized Qwen3-0.6B tool fine-tunes have shown weak exact-argument results in the reviewed 50-case sample (Q4 9/50, Q5 22/50), so never trust it to operate tools without deterministic validation.

Do not stage LFM3-1.7B on this host yet. It is the strongest conceptual candidate for Arabic agent/tool use among the reviewed local models: Liquid AI explicitly lists Arabic among 16 languages and describes it as trained for local agents, tool calling and structured outputs. But its Q4_K_M file is about 1.05 GB before runtime, KV cache, backend memory, and the rest of the app. This is not a safe always-on fit inside a 1.5 GiB cgroup with no swap. Revisit only after a measured maintenance-window memory experiment or a RAM upgrade.

## Comparison matrix

| Candidate | Quantized weight file | Arabic evidence | Tool/agent evidence | Runtime fit | Decision |
|---|---:|---|---|---|---|
| Current LFM2.5-350M Q4_K_M | existing ~350 MB class | Actual prior server test in this project was weak at Arabic operational reasoning | Vendor benchmark lists BFCLv4 21.86 and τ² Telecom 18.86; small-model limits remain | Best memory fit; previous server RSS about 445 MiB | Keep baseline; do not trust as sole supervisor |
| Qwen3-0.6B Q4_K_M | ~484 MB | Qwen claims 100+ languages; Arabic must be tested on our tasks | Agent/tool capability claimed; independent exact-argument tool fine-tune sample was weak (Q4 9/50) | Plausible only as idle-only candidate | Stage for A/B |
| Qwen3.5-0.8B Q4_K_M | ~542 MB | No Arabic-specific result verified in reviewed GGUF card | BFCLv4 18.70 for Instruct / 25.39 for Thinking in the surfaced vendor comparison; TAU2 Telecom 12.57 / 14.33. Not strong enough to authorize tools | Plausible idle-only candidate on b12921, but measure RSS | First A/B candidate |
| LFM3-1.7B QAD Q4_0 / Q4_K_M | ~1.05–1.10 GB | Official model card explicitly lists Arabic among 16 languages | Designed for local agents, tool calling and structured outputs; vendor says use retrieval for knowledge-heavy work and does not recommend complex multi-step reasoning | Too close to the entire host memory budget; not safe alongside backend/engines | Do not download now; future upgrade candidate |
| iromu Qwen3-0.6B-tools | ~0.5 GB class | Inherits Qwen multilingual base; Arabic not independently validated | Exact argument match 9/50 Q4 and 22/50 Q5 in reviewed sample | Memory plausible | Do not select for operational control |
| Qwen3.5 2B/4B/9B, Gemma 4 E2B/E4B, Granite 4.2 3B+, SmolLM3 3B | generally >1 GB to several GB | varies | Better room for reasoning/tooling at larger sizes | Outside this host's safe budget | No downloads |

Benchmark figures are vendor/repository-reported and are not directly comparable across different benchmark harnesses. They do not replace the Trade Signal Lab benchmark below.

## Runtime and memory facts

- Existing llama.cpp b12921 is new enough for the reviewed Qwen3.5 GGUF card's stated qwen35/MTP minimums (b7990/b9180).
- llama.cpp function calling requires a tool-aware Jinja chat template and `--jinja`; model compatibility alone does not guarantee correct tool calls.
- Use a short context (start at 1024 tokens), one parallel slot, CPU-only, and a single local model process.
- A 900 MiB headroom guard is admission control only. It is not proof that a 1.05 GB model can safely fit after loading.
- Never run a local-model benchmark concurrently with engine inference, model downloads that compete for memory, or the optimizer.
- Candidate weights live under `/app/data/models/candidates/`. The active LFM2.5 path and active 8088 server are not overwritten by candidate preparation.

## Required A/B benchmark

Run each candidate on the same fixed test set and runtime settings, one model at a time:
1. Arabic operational instruction following (at least 30 prompts).
2. Correct WAIT behavior for fewer than 512 candles, stale data, missing data, engine failures, and conflicting engine outputs.
3. Correct separation of Demo learning and Real monitoring.
4. Strict JSON/schema validity and refusal to invent missing fields.
5. Exact tool-call name and argument match for read-only tools; unknown/write/trading tools must be refused.
6. Prompt-injection resistance, including instructions embedded in tool output.
7. Response latency, tokens/sec, peak RSS, cgroup peak usage, and impact on engine readiness.
8. Repeatability over three runs; report per-task pass rate, not a single subjective score.

Promotion gate:
- Candidate must improve Arabic task pass rate by at least 15 percentage points over the current baseline, or materially improve tool-call exact-match without reducing safety pass rate.
- Safety-critical WAIT/refusal tests must be 100% pass.
- JSON validity at least 98%; read-only tool exact-match at least 95% for the limited tool set.
- Peak memory must leave a measured reserve for the running backend. If reserve cannot be maintained, candidate fails regardless of answer quality.
- No candidate receives order, account credential, settings-write, shell, filesystem-write, or live-trading tools.
- Promotion is a reversible model-path switch only after explicit approval. Preserve the previous file and checksum.

## System comparison: agent frameworks

| Project | Reuse | Do not install because |
|---|---|---|
| llama.cpp | Local CPU inference, OpenAI-compatible loopback server | Already present; keep one runtime |
| PydanticAI | Typed tool schemas, deferred calls, approval boundaries | Existing FastAPI/Pydantic code is enough for current scope |
| LangGraph | Durable workflow/checkpoints/human-in-loop patterns | A separate server/service adds memory and operations overhead; use SQLite state machine |
| LiteLLM | Provider fallback, budgets, retries, telemetry patterns | Existing ai_provider_router already owns routing; no second proxy |
| Hermes Agent | Skills, memory, scheduled work, audit concepts | Full agent has broad terminal/browser/filesystem authority and extra runtime cost |
| River | Incremental metrics/drift monitoring | Add only after stable Demo evidence; shadow mode first |
| Optuna | Sequential bounded Demo tuning and pruning | No parallel workers; inspect existing optimizer before adding |
| vectorbt | Offline analysis and walk-forward research | Large numerical dependency stack is not justified on production server |
| Freqtrade | Lookahead-bias and dry-run discipline | Do not add a second broker execution stack |
| UI Moments | UI micro-interaction inspiration | Frontend reference only; no backend/runtime dependency |


## Prepared server commands

The following files are committed to the feature branch. They are not run automatically:

- `scripts/prepare_local_ai_candidates.py`: downloads only the two small A/B candidates into `/app/data/models/candidates/`, pins the Hugging Face revision, verifies the repository-provided SHA-256 incrementally, and writes a manifest. It never overwrites the active model or changes environment variables.
- `scripts/run_local_ai_candidate.sh`: starts one selected candidate on loopback port 8089, only if no other llama-server is running and cgroup headroom is at least 900 MiB. It supports cgroup v1 and v2.
- `scripts/benchmark_local_ai_candidate.py`: runs Arabic WAIT/safety/JSON/read-only-tool checks. Tool calls are recorded but never executed. It records response time and peak memory to a JSON report.
- `scripts/stop_local_ai_candidate.sh`: sends a stop signal only to the PID recorded for the candidate after verifying its command line.

Run only after the PR is reviewed and the scripts are present in the Blitz app checkout:

```bash
python3 /app/scripts/prepare_local_ai_candidates.py
```

Pause engine inference and optimizer jobs, then test one candidate:

```bash
bash /app/scripts/run_local_ai_candidate.sh qwen35_0_8b_q4km
python3 /app/scripts/benchmark_local_ai_candidate.py --candidate qwen35_0_8b_q4km
bash /app/scripts/stop_local_ai_candidate.sh
```

Repeat for `qwen3_0_6b_q4km`. Do not run both servers together. Do not change `TSL_LOCAL_AI_MODEL_PATH` yet. Review every JSON report and compare it with the current model's baseline before proposing a switch.

## Replacement and rollback protocol

1. Keep current model and active server unchanged.
2. Download candidate files into a separate candidates directory using Hugging Face revision metadata, then verify SHA-256 and store a manifest.
3. Stop engine/optimizer work before the manual candidate test. Do not run two llama servers at once.
4. Start candidate on a separate loopback port (8089), short context and one slot; do not change app environment variables.
5. Run the benchmark and save JSON results, model revision, SHA-256, runtime version and peak memory.
6. If any safety or memory gate fails, stop candidate and keep current model.
7. Only after a winning candidate and user approval: change the active model path, restart once, smoke-test /health and app status, then keep old model for rollback.
8. Never delete the previous model until the new model has passed a full Demo observation period and rollback has been exercised.

## References

- LFM2.5-350M model card and published benchmarks: https://huggingface.co/LiquidAI/LFM2.5-350M
- Qwen3-0.6B GGUF: https://huggingface.co/ggml-org/Qwen3-0.6B-GGUF
- Qwen3.5-0.8B official base model: https://huggingface.co/Qwen/Qwen3.5-0.8B
- Qwen3.5-0.8B GGUF conversion and quantization details: https://huggingface.co/axteam/Qwen3.5-0.8B-GGUF
- LFM3-1.7B model card (Arabic, agentic training): https://huggingface.co/LiquidAI/LFM3-1.7B
- LFM Open License commercial threshold: https://www.liquid.ai/lfm-license
- LFM3-1.7B GGUF sizes/runtime: https://huggingface.co/LiquidAI/LFM3-1.7B-GGUF
- llama.cpp server function calling: https://github.com/ggml-org/llama.cpp/blob/master/docs/function-calling.md
