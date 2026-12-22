function upstreamUrl(path, search, env) {
  // The upstream origin is allowlisted by backendOrigin, but that only constrains the base a
  // relative path is resolved against. A request path that begins with "//" resolves to a
  // different host entirely - new URL("//evil.example/x", "https://api.example") is
  // https://evil.example/x - so the resolved target is checked again after it is built. This is
  // the one place an upstream URL is constructed, so no caller can skip the check.
  const origin = backendOrigin(env);
  const built = new URL(String(path || "/") + String(search || ""), origin);
  if (built.protocol !== "https:" || built.origin !== origin ||
      built.username || built.password) {
    throw new Error("upstream_target_not_allowlisted");
  }
  return built;
}

function backendOrigin(env) {
  const configured = String(env?.TSL_BACKEND_ORIGIN || "").trim();
  const allowed = String(env?.TSL_BACKEND_ALLOWED_HOSTS || "").split(",")
    .map(value => value.trim().toLowerCase()).filter(Boolean);
  if (!configured) throw new Error("backend_origin_not_configured");
  let parsed;
  try { parsed = new URL(configured); } catch { throw new Error("backend_origin_invalid"); }
  if (parsed.protocol !== "https:" || parsed.username || parsed.password ||
      parsed.pathname !== "/" || parsed.search || parsed.hash ||
      !allowed.includes(parsed.hostname.toLowerCase())) {
    throw new Error("backend_origin_not_allowlisted_https");
  }
  return parsed.origin;
}


const MCP_PROTOCOL_VERSION = "2025-03-26";
const MAX_MCP_BODY_BYTES = 12 * 1024;
const CONTROL_TOOLS = [
  {
    name: "tsl_health",
    description: "Read the public backend health status. No trading or account data.",
    inputSchema: { type: "object", properties: {}, additionalProperties: false },
  },
  {
    name: "tsl_supervisor_status",
    description: "Read sanitized AI provider, supervisor and local runtime status. Never returns API keys.",
    inputSchema: { type: "object", properties: {}, additionalProperties: false },
  },
  {
    name: "tsl_local_ai_status",
    description: "Read sanitized server-local AI readiness. Does not expose model paths or raw memory details.",
    inputSchema: { type: "object", properties: {}, additionalProperties: false },
  },
  {
    name: "tsl_recent_events",
    description: "Read a bounded list of sanitized system or Demo operational events. Real-account event details are not available through this tool.",
    inputSchema: {
      type: "object",
      properties: {
        account_mode: { type: "string", enum: ["system", "demo"], default: "system" },
        limit: { type: "integer", minimum: 1, maximum: 50, default: 20 },
      },
      additionalProperties: false,
    },
  },
];

function constantTimeEqual(left, right) {
  const a = new TextEncoder().encode(String(left || ""));
  const b = new TextEncoder().encode(String(right || ""));
  // Fixed work independent of either token length; tokens longer than 128 bytes fail.
  let diff = a.length ^ b.length;
  diff |= a.length > 128 ? 1 : 0;
  diff |= b.length > 128 ? 1 : 0;
  for (let i = 0; i < 128; i++) diff |= (a[i] || 0) ^ (b[i] || 0);
  return diff === 0;
}

async function readBoundedBody(request, maxBytes) {
  const reader = request.body?.getReader();
  if (!reader) return "";
  const chunks = [];
  let total = 0;
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    total += value.byteLength;
    if (total > maxBytes) {
      try { await reader.cancel("request_body_too_large"); } catch {}
      throw new RangeError("request_body_too_large");
    }
    chunks.push(value);
  }
  const bytes = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return new TextDecoder().decode(bytes);
}

function jsonRpcResponse(id, result, status = 200) {
  return Response.json(
    { jsonrpc: "2.0", id: id ?? null, result },
    { status, headers: { "cache-control": "no-store", "mcp-protocol-version": MCP_PROTOCOL_VERSION } },
  );
}

function jsonRpcError(id, code, message, status = 200) {
  return Response.json(
    { jsonrpc: "2.0", id: id ?? null, error: { code, message } },
    { status, headers: { "cache-control": "no-store", "mcp-protocol-version": MCP_PROTOCOL_VERSION } },
  );
}

async function fetchControlOrigin(path, env, requestId) {
  if (!env?.TSL_CONTROL_TOKEN || String(env.TSL_CONTROL_TOKEN).length < 32 ||
      String(env.TSL_CONTROL_TOKEN).length > 128 ||
      String(env.TSL_CONTROL_TOKEN) === String(env.TSL_API_TOKEN || "")) {
    throw new Error("control_backend_secret_not_configured");
  }
  const headers = new Headers({
    "accept": "application/json",
    "x-tsl-control-token": env.TSL_CONTROL_TOKEN,
    "x-tsl-request-id": requestId,
  });
  if (env.TSL_API_TOKEN) headers.set("authorization", `Bearer ${env.TSL_API_TOKEN}`);
  const response = await fetch(new Request(upstreamUrl(path, "", env).toString(), {
    method: "GET",
    headers,
    redirect: "manual",
  }));
  if (response.status < 200 || response.status >= 300) {
    throw new Error(`backend_read_failed_${response.status}`);
  }
  const text = await response.text();
  if (text.length > 64 * 1024) throw new Error("backend_response_too_large");
  try { return JSON.parse(text); } catch { throw new Error("backend_returned_invalid_json"); }
}

async function callControlTool(name, args, env, requestId) {
  if (!args || typeof args !== "object" || Array.isArray(args)) {
    throw new Error("tool_arguments_must_be_an_object");
  }
  if (name === "tsl_health") {
    if (Object.keys(args).length) throw new Error("tool_does_not_accept_arguments");
    return fetchControlOrigin("/__tsl/control/health", env, requestId);
  }
  if (name === "tsl_supervisor_status") {
    if (Object.keys(args).length) throw new Error("tool_does_not_accept_arguments");
    return fetchControlOrigin("/__tsl/control/supervisor", env, requestId);
  }
  if (name === "tsl_local_ai_status") {
    if (Object.keys(args).length) throw new Error("tool_does_not_accept_arguments");
    return fetchControlOrigin("/__tsl/control/local-ai", env, requestId);
  }
  if (name === "tsl_recent_events") {
    const allowed = new Set(["account_mode", "limit"]);
    if (Object.keys(args).some(key => !allowed.has(key))) throw new Error("unsupported_tool_argument");
    const mode = args.account_mode ?? "system";
    const limit = args.limit ?? 20;
    if (!["system", "demo"].includes(mode)) throw new Error("account_mode_must_be_system_or_demo");
    if (!Number.isInteger(limit) || limit < 1 || limit > 50) throw new Error("limit_must_be_between_1_and_50");
    const query = new URLSearchParams({ account_mode: mode, limit: String(limit) });
    return fetchControlOrigin(`/__tsl/control/events?${query.toString()}`, env, requestId);
  }
  throw new Error("tool_not_allowed");
}

async function handleMcpRequest(request, env, requestId) {
  if (request.method !== "POST") {
    return new Response("Method not allowed", { status: 405, headers: { "allow": "POST", "cache-control": "no-store" } });
  }
  const expected = env?.TSL_CONTROL_TOKEN || "";
  if (String(expected).length < 32 || String(expected).length > 128 ||
      String(expected) === String(env?.TSL_API_TOKEN || "")) {
    return Response.json({ error: "control_gateway_not_configured" }, { status: 503, headers: { "cache-control": "no-store" } });
  }
  const authorization = request.headers.get("authorization") || "";
  const supplied = authorization.toLowerCase().startsWith("bearer ") ? authorization.slice(7).trim() : "";
  if (!constantTimeEqual(supplied, expected)) {
    return Response.json({ error: "authentication_required" }, {
      status: 401, headers: { "www-authenticate": "Bearer", "cache-control": "no-store" },
    });
  }
  const contentType = request.headers.get("content-type") || "";
  const mediaType = contentType.split(";")[0].trim().toLowerCase();
  if (mediaType !== "application/json") {
    return new Response("Content-Type must be application/json", { status: 415, headers: { "cache-control": "no-store" } });
  }
  const declaredLength = Number(request.headers.get("content-length") || 0);
  if (declaredLength > MAX_MCP_BODY_BYTES) {
    return new Response("Request body too large", { status: 413, headers: { "cache-control": "no-store" } });
  }
  let raw;
  try {
    raw = await readBoundedBody(request, MAX_MCP_BODY_BYTES);
  } catch (error) {
    if (error instanceof RangeError && error.message === "request_body_too_large") {
      return new Response("Request body too large", { status: 413, headers: { "cache-control": "no-store" } });
    }
    return new Response("Unable to read request body", { status: 400, headers: { "cache-control": "no-store" } });
  }
  let message;
  try { message = JSON.parse(raw); } catch {
    return jsonRpcError(null, -32700, "Parse error");
  }
  if (!message || Array.isArray(message) || typeof message !== "object" || message.jsonrpc !== "2.0" ||
      typeof message.method !== "string") {
    return jsonRpcError(message?.id, -32600, "Invalid Request");
  }
  const id = message.id;
  const hasId = Object.prototype.hasOwnProperty.call(message, "id");
  if (hasId && !(typeof id === "string" || (typeof id === "number" && Number.isFinite(id)))) {
    return jsonRpcError(null, -32600, "Invalid Request id");
  }
  if (!hasId && message.method === "notifications/initialized") {
    return new Response(null, { status: 202, headers: { "cache-control": "no-store" } });
  }
  if (!hasId) return jsonRpcError(null, -32600, "Request id is required");
  if (message.method === "initialize") {
    return jsonRpcResponse(id, {
      protocolVersion: MCP_PROTOCOL_VERSION,
      capabilities: { tools: {} },
      serverInfo: { name: "trade-signal-lab-control", version: "1.0.0" },
      instructions: "Read-only operations only. No shell, source edits, trading, account mutations, or secret access.",
    });
  }
  if (message.method === "ping") return jsonRpcResponse(id, {});
  if (message.method === "tools/list") {
    return jsonRpcResponse(id, { tools: CONTROL_TOOLS });
  }
  if (message.method === "tools/call") {
    const params = message.params || {};
    const name = params.name;
    const args = params.arguments ?? {};
    if (typeof name !== "string" || !CONTROL_TOOLS.some(tool => tool.name === name)) {
      return jsonRpcError(id, -32602, "Tool is not allowed");
    }
    try {
      const data = await callControlTool(name, args, env, requestId);
      console.log(JSON.stringify({ event: "mcp_read_tool", tool: name, request_id: requestId }));
      return jsonRpcResponse(id, {
        content: [{ type: "text", text: JSON.stringify(data) }],
        structuredContent: data,
        isError: false,
      });
    } catch (error) {
      const safeMessage = error instanceof Error ? error.message : "control_tool_failed";
      console.warn(JSON.stringify({ event: "mcp_read_tool_failed", tool: name, request_id: requestId, reason: safeMessage.slice(0, 80) }));
      return jsonRpcResponse(id, {
        content: [{ type: "text", text: safeMessage }],
        isError: true,
      });
    }
  }
  return jsonRpcError(id, -32601, "Method not found");
}



const BACKUP_MAX_BYTES = 24 * 1024 * 1024;
const BACKUP_KEEP = 12;
const BACKUP_TABLES = ["cycles", "decisions", "engine_runs", "costs", "engine_forecasts",
                       "meta_decisions", "engine_skill"];

function backupToken(env) {
  const token = String(env?.TSL_BACKUP_TOKEN || "");
  if (token.length < 32 || token.length > 128) return null;
  return token;
}

function backupAuthorized(request, env) {
  const expected = backupToken(env);
  if (!expected) return false;
  const supplied = String(request.headers.get("x-tsl-backup-token") || "");
  if (supplied.length !== expected.length) return false;
  let mismatch = 0;
  for (let index = 0; index < expected.length; index += 1) {
    mismatch |= supplied.charCodeAt(index) ^ expected.charCodeAt(index);
  }
  return mismatch === 0;
}

function backupJson(body, status, edgeRequestId) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", "cache-control": "no-store",
               "x-tsl-edge-gateway": "cloudflare", "x-tsl-request-id": edgeRequestId },
  });
}

async function handleBackupRequest(request, env, edgeRequestId, incoming) {
  if (!backupToken(env)) {
    return backupJson({ status: "not_configured", component: "backup",
                        reason: "TSL_BACKUP_TOKEN missing or too short" }, 503, edgeRequestId);
  }
  if (!backupAuthorized(request, env)) {
    return backupJson({ status: "forbidden" }, 403, edgeRequestId);
  }
  const store = env?.TSL_BACKUPS;
  if (!store || typeof store.put !== "function") {
    return backupJson({ status: "not_configured", component: "backup",
                        reason: "TSL_BACKUPS KV binding missing" }, 503, edgeRequestId);
  }
  if (request.method === "POST" && incoming.pathname === "/__tsl/backup") {
    const declared = Number(request.headers.get("content-length") || 0);
    if (declared > BACKUP_MAX_BYTES) {
      return backupJson({ status: "too_large", limit_bytes: BACKUP_MAX_BYTES }, 413, edgeRequestId);
    }
    const text = await request.text();
    if (text.length > BACKUP_MAX_BYTES) {
      return backupJson({ status: "too_large", limit_bytes: BACKUP_MAX_BYTES }, 413, edgeRequestId);
    }
    let payload;
    try { payload = JSON.parse(text); } catch { return backupJson({ status: "invalid_json" }, 400, edgeRequestId); }
    if (!payload || payload.kind !== "journal") {
      return backupJson({ status: "not_a_journal_payload" }, 400, edgeRequestId);
    }
    const tables = payload.tables && typeof payload.tables === "object" ? Object.keys(payload.tables) : [];
    const foreign = tables.filter(name => !BACKUP_TABLES.includes(name));
    if (foreign.length) {
      return backupJson({ status: "unknown_tables", tables: foreign }, 400, edgeRequestId);
    }
    const created = Number(payload.created_at || 0) || Math.floor(Date.now() / 1000);
    const key = `journal/${created}-${edgeRequestId.slice(0, 8)}`;
    const metadata = { created_at: created, total_rows: Number(payload.total_rows || 0),
                       counts: payload.counts || {}, bytes: text.length,
                       received_at: new Date().toISOString() };
    await store.put(key, text, { metadata });
    await store.put("journal/latest", text, { metadata: { ...metadata, key } });
    await store.put(`journal/index/${created}-${edgeRequestId.slice(0, 8)}`,
                    JSON.stringify(metadata), { metadata });
    const listed = await store.list({ prefix: "journal/", limit: 1000 });
    const keys = (listed.keys || []).filter(entry => /^journal\/\d/.test(entry.name))
      .sort((a, b) => (Number(a.metadata?.created_at || 0)) - (Number(b.metadata?.created_at || 0)));
    const excess = keys.slice(0, Math.max(0, keys.length - BACKUP_KEEP));
    for (const entry of excess) { await store.delete(entry.name); }
    return backupJson({ status: "stored", key, bytes: text.length, total_rows: metadata.total_rows,
                        counts: metadata.counts, kept: Math.min(keys.length, BACKUP_KEEP) },
                      201, edgeRequestId);
  }
  if (request.method === "GET" && incoming.pathname === "/__tsl/backup/latest") {
    const stored = await store.getWithMetadata("journal/latest");
    if (!stored || !stored.value) return backupJson({ status: "empty" }, 404, edgeRequestId);
    return new Response(stored.value, {
      status: 200,
      headers: { "content-type": "application/json", "cache-control": "no-store",
                 "x-tsl-edge-gateway": "cloudflare", "x-tsl-request-id": edgeRequestId,
                 "x-tsl-backup-created-at": String(stored.metadata?.created_at || "") },
    });
  }
  if (request.method === "GET" && incoming.pathname === "/__tsl/backup/list") {
    const listed = await store.list({ prefix: "journal/", limit: 1000 });
    const entries = (listed.keys || []).filter(entry => /^journal\/\d/.test(entry.name))
      .map(entry => ({ key: entry.name, ...entry.metadata }));
    return backupJson({ status: "ok", count: entries.length, backups: entries }, 200, edgeRequestId);
  }
  return backupJson({ status: "not_found" }, 404, edgeRequestId);
}

export default {
  async fetch(request, env) {
    const startedAt = Date.now();
    const edgeRequestId = request.headers.get("cf-ray") || crypto.randomUUID();
    const incoming = new URL(request.url);
    // Report an unconfigured proxy cleanly before constructing an upstream URL.
    if (request.method === "GET" && incoming.pathname === "/__tsl/edge-health"
        && !String(env?.TSL_BACKEND_ORIGIN || "").trim()) {
      return Response.json({
        status: "not_configured", component: "cloudflare_worker", worker: "trade-signal-lab",
        request_id: edgeRequestId, observed_at: new Date().toISOString(),
        proxy_origin_configured: false, upstream_application_probed: false,
        upstream_ok: false, upstream_status: 0,
      }, { status: 503, headers: {
        "cache-control": "no-store", "x-tsl-edge-gateway": "cloudflare",
        "x-tsl-request-id": edgeRequestId, "x-tsl-upstream-status": "0",
      }});
    }
    // The journal backup lands here and goes no further. It is not proxied to the app, it is
    // not readable without the token, and the app is the only thing that writes it. The
    // credential lives in the Worker's own secrets and in the app's Variables panel; it is
    // never in a request log, a query string, or a shell command.
    if (incoming.pathname === "/__tsl/backup" || incoming.pathname.startsWith("/__tsl/backup/")) {
      return handleBackupRequest(request, env, edgeRequestId, incoming);
    }
    // Both legacy and canonical paths expose only the dedicated-token read-only MCP allowlist.
    // No arbitrary upstream MCP forwarding is permitted.
    if (incoming.pathname === "/blitz-mcp" || incoming.pathname === "/mcp") {
      return handleMcpRequest(request, env, edgeRequestId);
    }
    let target;
    try {
      target = upstreamUrl(incoming.pathname, incoming.search, env);
    } catch (error) {
      console.warn(JSON.stringify({
        event: "upstream_target_rejected",
        request_id: edgeRequestId,
        path: incoming.pathname,
        reason: error instanceof Error ? error.message : "UnknownError",
      }));
      return new Response("Bad gateway target", {
        status: 400,
        headers: { "cache-control": "no-store", "x-tsl-edge-gateway": "cloudflare",
                   "x-tsl-request-id": edgeRequestId },
      });
    }
    const isWebSocket = request.headers.get("Upgrade")?.toLowerCase() === "websocket";

    // Public, read-only edge probe for the local AI supervisor. This route does not
    // contact the application origin and never exposes secrets or account data.
    if (request.method === "GET" && incoming.pathname === "/__tsl/edge-health") {
      let upstreamStatus = 0;
      let upstreamOk = false;
      try {
        const healthResponse = await fetch(upstreamUrl("/health", "", env).toString(), {
          method: "GET",
          headers: { accept: "application/json" },
          redirect: "manual",
          signal: AbortSignal.timeout(3000),
        });
        upstreamStatus = healthResponse.status;
        if (healthResponse.status === 200) {
          const healthPayload = await healthResponse.json();
          upstreamOk = healthPayload?.status === "ok";
        }
      } catch (error) {
        console.warn(JSON.stringify({
          event: "upstream_health_probe_error",
          request_id: edgeRequestId,
          error_name: error instanceof Error ? error.name : "UnknownError",
        }));
      }
      return Response.json({
        status: upstreamOk ? "ok" : "degraded",
        component: "cloudflare_worker",
        worker: "trade-signal-lab",
        request_id: edgeRequestId,
        observed_at: new Date().toISOString(),
        proxy_origin_configured: Boolean(String(env?.TSL_BACKEND_ORIGIN || "").trim()),
        upstream_application_probed: true,
        upstream_ok: upstreamOk,
        upstream_status: upstreamStatus,
      }, {
        status: upstreamOk ? 200 : 503,
        headers: {
          "cache-control": "no-store",
          "x-tsl-edge-gateway": "cloudflare",
          "x-tsl-request-id": edgeRequestId,
          "x-tsl-upstream-status": String(upstreamStatus),
        },
      });
    }

    // WebSocket upgrades must be forwarded intact. Do not rebuild the 101 response:
    // the Workers runtime owns the upgraded socket and returns the upstream response.
    if (isWebSocket) {
      try {
        const headers = new Headers(request.headers);
        headers.delete("host");
        headers.delete("cf-connecting-ip");
        headers.delete("cf-ray");
        headers.delete("x-tsl-edge-secret");
        if (env?.TSL_EDGE_ORIGIN_SECRET) headers.set("x-tsl-edge-secret", env.TSL_EDGE_ORIGIN_SECRET);
        headers.set("x-tsl-request-id", edgeRequestId);
        const upstreamRequest = new Request(target.toString(), {
          method: "GET",
          headers,
          redirect: "manual",
        });
        const upstream = await fetch(upstreamRequest);
        if (upstream.status !== 101 || !upstream.webSocket) {
          console.warn(JSON.stringify({
            event: "websocket_upgrade_rejected",
            request_id: edgeRequestId,
            path: incoming.pathname,
            upstream_status: upstream.status,
            duration_ms: Date.now() - startedAt,
          }));
          return new Response("WebSocket upstream unavailable", {
            status: upstream.status >= 400 ? upstream.status : 502,
            headers: {
              "cache-control": "no-store",
              "x-tsl-edge-gateway": "cloudflare",
              "x-tsl-request-id": edgeRequestId,
              "x-tsl-upstream-status": String(upstream.status),
            },
          });
        }
        console.log(JSON.stringify({
          event: "websocket_upgraded",
          request_id: edgeRequestId,
          path: incoming.pathname,
          duration_ms: Date.now() - startedAt,
        }));
        return upstream;
      } catch (error) {
        console.error(JSON.stringify({
          event: "websocket_upstream_error",
          request_id: edgeRequestId,
          path: incoming.pathname,
          error_name: error instanceof Error ? error.name : "UnknownError",
          duration_ms: Date.now() - startedAt,
        }));
        return new Response("WebSocket upstream unavailable", {
          status: 502,
          headers: {
            "cache-control": "no-store",
            "x-tsl-edge-gateway": "cloudflare",
            "x-tsl-request-id": edgeRequestId,
            "x-tsl-upstream-status": "unavailable",
          },
        });
      }
    }

    // Normal HTTP requests remain uncached and retain the existing proxy behavior.
    const headers = new Headers(request.headers);
    headers.delete("host");
    headers.delete("cf-connecting-ip");
    headers.delete("cf-ray");
    headers.delete("x-tsl-edge-secret");
    if (env?.TSL_EDGE_ORIGIN_SECRET) headers.set("x-tsl-edge-secret", env.TSL_EDGE_ORIGIN_SECRET);
    // The isolated runner holds only its narrow research token. Inject the backend
    // API credential here for these two fixed routes; never expose it to the runner.
    if (incoming.pathname === "/ai/supervisor/research-snapshot" ||
        incoming.pathname === "/ai/supervisor/research-evidence") {
      headers.delete("x-api-key");
      headers.delete("authorization");
      if (env?.TSL_API_TOKEN) headers.set("authorization", `Bearer ${env.TSL_API_TOKEN}`);
    }
    headers.set("x-tsl-request-id", edgeRequestId);
    for (const name of [
      "connection", "keep-alive", "proxy-authenticate",
      "proxy-authorization", "te", "trailer",
      "transfer-encoding", "upgrade",
    ]) headers.delete(name);

    const upstreamRequest = new Request(target.toString(), {
      method: request.method,
      headers,
      body: ["GET", "HEAD"].includes(request.method) ? undefined : request.body,
      redirect: "manual",
    });

    try {
      const upstream = await fetch(upstreamRequest, {
        cf: { cacheTtl: 0, cacheEverything: false },
      });
      const responseHeaders = new Headers(upstream.headers);
      const durationMs = Date.now() - startedAt;
      responseHeaders.set("x-tsl-edge-gateway", "cloudflare");
      responseHeaders.set("x-tsl-request-id", edgeRequestId);
      responseHeaders.set("x-tsl-upstream-status", String(upstream.status));
      responseHeaders.set("x-tsl-edge-duration-ms", String(durationMs));
      responseHeaders.set("cache-control", "no-store");
      console.log(JSON.stringify({
        event: "upstream_response",
        request_id: edgeRequestId,
        method: request.method,
        path: incoming.pathname,
        upstream_status: upstream.status,
        duration_ms: durationMs,
      }));
      return new Response(upstream.body, {
        status: upstream.status,
        statusText: upstream.statusText,
        headers: responseHeaders,
      });
    } catch (error) {
      console.error(JSON.stringify({
        event: "upstream_fetch_error",
        request_id: edgeRequestId,
        method: request.method,
        path: incoming.pathname,
        error_name: error instanceof Error ? error.name : "UnknownError",
        duration_ms: Date.now() - startedAt,
      }));
      return Response.json(
        {
          status: "unavailable",
          component: "upstream_api",
          gateway: "cloudflare",
          request_id: edgeRequestId,
        },
        {
          status: 502,
          headers: {
            "cache-control": "no-store",
            "x-tsl-edge-gateway": "cloudflare",
            "x-tsl-request-id": edgeRequestId,
            "x-tsl-upstream-status": "unavailable",
            "x-tsl-edge-duration-ms": String(Date.now() - startedAt),
          },
        },
      );
    }
  },
};
