# Local AI supervisor tools — staged integration

The model remains on the backend loopback interface. Android contains no GGUF weights,
inference runtime, or provider secrets.

## Read-only tools
The local chat gateway advertises a closed allowlist: system overview, engine configuration,
strategy configuration, forward-only engine accuracy for the eight approved engines on 1m/5m/15m/30m/1h/4h,
Demo learning metrics, sanitized Real activity, and AI provider/quota health. Unknown tools and non-empty arguments are rejected. No credentials, arbitrary files,
broker clients, order execution, risk-limit changes, or configuration writes are exposed.

At most three tool calls are executed per chat turn. Tool names must match the closed allowlist, call IDs must be unique, and argument payloads are size-bounded. Local inference requests are serialized within one backend process and the memory guard is checked again after acquiring the lock. A model/template that does not emit
OpenAI-style tool calls falls back to ordinary chat. llama.cpp is started with \`--jinja\`;
compatibility must still be smoke-tested on the actual server.

## Cloudflare edge supervision

The local AI exposes a read-only `get_cloudflare_edge_health` tool and includes its result
in the project control-plane snapshot. It probes the fixed public Worker health route over
HTTPS with a short timeout, no redirects, and no proxy environment variables. The Worker
health route is deliberately independent of the upstream application: a healthy edge probe
confirms that the Worker responds, not that Blitz or Exness is healthy. The endpoint returns
only Worker identity, a request ID, timestamp, and whether the proxy origin is configured.
No Cloudflare API token, broker credential, account data, or write action is exposed.

The probe becomes available after the Worker update is deployed. Until then, the local AI
reports the edge check as unreachable/unsupported rather than claiming success.

## Automatic chat fallback

When the quota-aware remote chat route has no usable provider result, `provider=auto`
may fall back to the local loopback model. The fallback first checks local server health
and the 900 MiB memory-headroom guard. Explicit provider selections do not silently switch
providers. This is a chat fallback only; it does not yet make the local model an autonomous
Demo experiment manager.

## Deliberate boundary
This is a read-only operational assistant, not unrestricted autonomous control.
Configuration writes remain behind authenticated, revision-checked engine/strategy APIs.
Any future AI-proposed change must be a separate proposal, validated on Demo, explicitly
approved, versioned, and rollback-capable. Real activity is monitoring-only and excluded
from Demo learning metrics.

## Server constraints
No installer is required for this work. Keep the already-installed model and llama.cpp runtime unchanged; do not run installation or model-download scripts.
The measured ~1.5 GiB cgroup limit is fixed. The backend blocks local-model requests unless at least 900 MiB of cgroup memory headroom is available. This is admission control, not a memory reservation. Local chat/startup and the eight-engine inference path share `_LOCAL_AI_EXECUTION_LOCK`, so they defer rather than overlap inside one backend process. This lock is process-local and does not coordinate independent optimizer processes or multiple server instances; those must remain disabled or be given their own durable/shared lease before concurrency is enabled. The local model remains intermittent, not a continuously running heavy supervisor. Do not install another model, runtime, framework, or dependency. Improve and benchmark only the existing local model.
