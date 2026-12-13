const ORIGIN = "https://bakar.prod.page";


function blitzTokenEqual(left, right) {
  const a = new TextEncoder().encode(String(left || ""));
  const b = new TextEncoder().encode(String(right || ""));
  const sameLength = a.byteLength === b.byteLength;
  const subtle = globalThis.crypto?.subtle;
  if (typeof subtle?.timingSafeEqual === "function") {
    // Compare equal-sized buffers on both paths so the expected token length
    // is not exposed by an early return.
    const probe = a.byteLength > 0 ? a : new Uint8Array(1);
    const equal = sameLength && a.byteLength > 0
      ? subtle.timingSafeEqual(a, b)
      : (subtle.timingSafeEqual(probe, probe), false);
    return sameLength && a.byteLength > 0 && equal;
  }
  // Node's test runtime may not expose Workers' timingSafeEqual extension.
  // Keep the same-length fallback constant-time for local unit tests.
  if (!sameLength || a.byteLength === 0) return false;
  let diff = 0;
  for (let i = 0; i < a.byteLength; i++) diff |= a[i] ^ b[i];
  return diff === 0;
}

async function proxyBlitzMcp(request, env, requestId) {
  if (request.method !== "POST") {
    return new Response("Method not allowed", { status: 405, headers: { allow: "POST", "cache-control": "no-store" } });
  }
  const callerToken = env?.TSL_CONTROL_TOKEN || env?.TSL_API_TOKEN || "";
  const blitzToken = env?.BLITZ_API_TOKEN || "";
  const auth = request.headers.get("authorization") || "";
  const supplied = auth.toLowerCase().startsWith("bearer ") ? auth.slice(7).trim() : "";
  if (String(callerToken).length < 32 || !blitzToken) {
    return Response.json({ error: "blitz_gateway_not_configured" }, { status: 503, headers: { "cache-control": "no-store" } });
  }
  if (!blitzTokenEqual(supplied, callerToken)) {
    return Response.json({ error: "authentication_required" }, { status: 401, headers: { "www-authenticate": "Bearer", "cache-control": "no-store" } });
  }
  const contentType = request.headers.get("content-type") || "";
  if (!contentType.toLowerCase().includes("application/json")) {
    return new Response("Content-Type must be application/json", { status: 415, headers: { "cache-control": "no-store" } });
  }
  const declaredLength = Number(request.headers.get("content-length") || 0);
  if (declaredLength > 256 * 1024) {
    return new Response("Request body too large", { status: 413, headers: { "cache-control": "no-store" } });
  }
  const raw = await request.arrayBuffer();
  if (raw.byteLength > 256 * 1024) {
    return new Response("Request body too large", { status: 413, headers: { "cache-control": "no-store" } });
  }
  const headers = new Headers({
    authorization: `Bearer ${blitzToken}`,
    "content-type": "application/json",
    accept: request.headers.get("accept") || "application/json, text/event-stream",
  });
  for (const name of ["mcp-protocol-version", "mcp-session-id", "last-event-id"]) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }
  headers.set("x-tsl-request-id", requestId);
  let upstream;
  try {
    upstream = await fetch(new Request("https://mcp.blitz.cloud/mcp", {
      method: "POST", headers, body: raw, redirect: "manual",
    }));
  } catch {
    return Response.json({ error: "blitz_upstream_unreachable", request_id: requestId }, { status: 502, headers: { "cache-control": "no-store" } });
  }
  const responseHeaders = new Headers();
  for (const name of ["content-type", "mcp-session-id", "mcp-protocol-version", "retry-after"]) {
    const value = upstream.headers.get(name);
    if (value) responseHeaders.set(name, value);
  }
  responseHeaders.set("cache-control", "no-store");
  responseHeaders.set("x-tsl-request-id", requestId);
  console.log(JSON.stringify({ event: "blitz_mcp_proxy", request_id: requestId, upstream_status: upstream.status }));
  return new Response(upstream.body, { status: upstream.status, headers: responseHeaders });
}

export default {
  async fetch(request, env) {
    const startedAt = Date.now();
    const edgeRequestId = request.headers.get("cf-ray") || crypto.randomUUID();
    const incoming = new URL(request.url);
    // BLITZ_MCP_PROXY: authenticated server-side bridge; the Blitz API key never leaves Worker secrets.
    if (incoming.pathname === "/blitz-mcp") {
      return proxyBlitzMcp(request, env, edgeRequestId);
    }
    const target = new URL(incoming.pathname + incoming.search, ORIGIN);
    const isWebSocket = request.headers.get("Upgrade")?.toLowerCase() === "websocket";

    // Public, read-only edge probe for the local AI supervisor. This route does not
    // contact the application origin and never exposes secrets or account data.
    if (request.method === "GET" && incoming.pathname === "/__tsl/edge-health") {
      let upstreamStatus = 0;
      let upstreamOk = false;
      try {
        const healthResponse = await fetch(new URL("/health", ORIGIN).toString(), {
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
        status: "ok",
        component: "cloudflare_worker",
        worker: "trade-signal-lab",
        request_id: edgeRequestId,
        observed_at: new Date().toISOString(),
        proxy_origin_configured: Boolean(ORIGIN),
        upstream_application_probed: true,
        upstream_ok: upstreamOk,
        upstream_status: upstreamStatus,
      }, {
        status: 200,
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
