# Server-local AI runtime

## Placement and safety
- The local LLM runs only on the Blitz/backend server through a separately managed llama.cpp server bound to 127.0.0.1.
- Android contains no GGUF weights, llama.cpp binary, inference runtime, or AI provider secrets. It calls authenticated backend endpoints only.
- The backend gateway rejects non-loopback URLs, disables proxy inheritance, bounds prompt size/output tokens, and refuses inference when the configured model is missing or cgroup memory headroom is below 400 MiB.
- The LLM is advisory only. It has no broker client, order tools, settings-write capability, risk-limit authority, or Real-trading toggle authority.
- Local AI is opt-in and disabled until the server install script is run and the model is placed on durable server storage.

## Configuration
- TSL_LOCAL_AI_ENABLED=true
- TSL_LOCAL_AI_BASE_URL=http://127.0.0.1:8088
- TSL_LOCAL_AI_MODEL_PATH=/app/data/models/LFM2.5-350M-Q4_K_M.gguf
- TSL_LOCAL_AI_MODEL_ALIAS=tsl-local

## Endpoints
- GET /ai/local/status: authenticated admin status without secrets or raw paths.
- POST /ai/local/chat: authenticated advisory conversation routed only to loopback llama.cpp.

## Operational constraints
Run one inference at a time in the server process manager, keep context modest, and pause/unload the local model during high-memory engine inference. The gateway memory guard is a last-resort check, not a substitute for OS-level memory limits. Measure peak RSS on the actual Blitz host before enabling automatic startup. The GGUF filename is a proposed install target, not proof that the selected model has passed runtime validation.

## Learning separation
Numeric trade outcomes must be reconciled and persisted by backend learning modules; an LLM response is never a training label. Demo and Real ledgers remain separate. Only closed, deduplicated, strategy-attributed, cost-verified trades can enter strategy-performance optimization. Real account history remains read-only and must not be sent to external AI providers.

## Android AI screen integration
The existing Android AI chat screen exposes a selectable "AI المحلي (الخادم)" option. The app sends only the conversation request to the authenticated backend endpoint; all inference happens in the loopback llama.cpp process on the server. The app does not download, store, or execute the GGUF model. The option appears as eligible only when the server health probe succeeds.
