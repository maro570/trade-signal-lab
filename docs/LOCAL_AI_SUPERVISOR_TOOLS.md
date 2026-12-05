# Local AI supervisor tools — staged integration

The model remains on the backend loopback interface. Android contains no GGUF weights,
inference runtime, or provider secrets.

## Read-only tools
The local chat gateway advertises a closed allowlist: system overview, engine configuration,
strategy configuration, Demo learning metrics, sanitized Real activity, and AI provider/quota
health. Unknown tools and non-empty arguments are rejected. No credentials, arbitrary files,
broker clients, order execution, risk-limit changes, or configuration writes are exposed.

At most three tool calls are executed per chat turn. A model/template that does not emit
OpenAI-style tool calls falls back to ordinary chat. llama.cpp is started with \`--jinja\`;
compatibility must still be smoke-tested on the actual server.

## Deliberate boundary
This is a read-only operational assistant, not unrestricted autonomous control.
Configuration writes remain behind authenticated, revision-checked engine/strategy APIs.
Any future AI-proposed change must be a separate proposal, validated on Demo, explicitly
approved, versioned, and rollback-capable. Real activity is monitoring-only and excluded
from Demo learning metrics.

## Server constraints
The installer remains opt-in and does not start the model or enable the backend feature.
The previously measured ~1.5 GiB cgroup limit makes concurrent local-model and heavy-engine
inference unsafe without measured headroom. Serialize workloads or upgrade server memory.
