# Secure Cloudflare Control Gateway and Research-Only Architecture

## Intent
Protect the public Cloudflare Worker from being used as a general MCP pass-through while retaining the existing application proxy and health probe. Provide a narrow, authenticated, read-only diagnostic surface. Apply useful architecture ideas from NautilusTrader, VectorBT, sktime, and River without adding heavyweight services to the constrained Blitz runtime.

## Goals
- Replace `/blitz-mcp` generic forwarding with a fixed MCP allowlist protected by a dedicated `TSL_CONTROL_TOKEN`.
- Preserve existing HTTP/WebSocket origin proxy behavior and truthful upstream health reporting.
- Expose only sanitized health, supervisor/provider/local-AI summaries, and bounded system/Demo event metadata.
- Redact query strings in Cloudflare observability; keep logs and enable sampled traces.
- Add expanding rolling-origin evaluation and Page-Hinkley drift evidence in the isolated research worker.
- Document how order lifecycle/idempotency principles map to existing Exness stores.

## Non-goals
- No shell, arbitrary URL, resource/file access, write, configuration mutation, account mutation, or order execution over MCP.
- No Real-account event payloads or broker credentials in the remote control API.
- No direct NautilusTrader, VectorBT, River, or sktime dependency in Blitz's production runtime.
- No change to live risk limits, account mode behavior, or trade authorization.

## Approaches
1. Merge PR #105 wholesale: rejected because it replaces the current Worker and weakens the existing upstream health probe.
2. Keep the generic Blitz MCP proxy and only change its token: rejected because a dedicated token does not constrain the upstream MCP tools.
3. Port the read-only MCP handler and backend router into the current Worker/backend, remove generic forwarding, preserve the current proxy and edge-health behavior, and adopt research algorithms in the isolated worker: selected because it closes the privilege gap without breaking the existing app gateway.

## Security contract
- Both `/blitz-mcp` and `/mcp` accept only JSON-RPC initialize, ping, initialized notification, tools/list, and tools/call for four named tools.
- Caller authentication requires `TSL_CONTROL_TOKEN` only; `TSL_API_TOKEN` is never a fallback.
- Worker-to-backend calls use fixed `https://bakar.prod.page/__tsl/control/*` paths, the same dedicated control token, and the existing bearer app token only when backend auth requires it.
- Events are limited to system or Demo and a maximum of 50 metadata-only records.
- Missing secrets fail closed with 503.

## Observability
- `redact_query_string=true`.
- Logs remain enabled and persisted.
- Traces are enabled at 5% head sampling to reduce ingestion volume. Cloudflare Free Observability currently includes 0.5 GB/day shared ingestion and seven-day retention; usage should be checked before increasing sampling.

## Research integration
- NautilusTrader: use explicit order lifecycle states, idempotent commands, and event/audit boundaries already present in the Exness execution store; do not embed its large runtime.
- VectorBT: use vectorized candidate comparison ideas in offline analysis only; no production signal or execution coupling.
- sktime: add expanding rolling-origin evaluation with non-overlapping future validation windows and no holdout tuning.
- River: add a one-sided Page-Hinkley detector over matured forecast sMAPE in the research worker; alerts remain advisory only.
- Existing StatsForecast and Evidently tools remain separate research dependencies.

## Constraints
- Blitz memory is approximately 1.56 GB with no swap.
- The live backend must not gain research-only dependencies.
- Demo and Real evidence remain isolated.
- No automatic promotion, live execution, or strategy mutation is introduced.
- Production deployment of the MCP endpoint requires the same random 32+ character token to be configured separately in Blitz and Cloudflare.

## Acceptance
- Worker tests prove unknown MCP methods/tools are rejected and no request is forwarded to `mcp.blitz.cloud`.
- Backend tests prove dedicated-token enforcement, sanitized fields, and Real event exclusion.
- Research tests prove chronological fold separation, no leakage, and drift detection on a sustained error increase.
- CI passes before merge.
