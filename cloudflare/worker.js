const ORIGIN = "https://bakar.prod.page";

export default {
  async fetch(request) {
    const startedAt = Date.now();
    const edgeRequestId = request.headers.get("cf-ray") || crypto.randomUUID();
    const incoming = new URL(request.url);
    const target = new URL(incoming.pathname + incoming.search, ORIGIN);
    const isWebSocket = request.headers.get("Upgrade")?.toLowerCase() === "websocket";

    // Public, read-only edge probe for the local AI supervisor. This route does not
    // contact the application origin and never exposes secrets or account data.
    if (request.method === "GET" && incoming.pathname === "/__tsl/edge-health") {
      return Response.json({
        status: "ok",
        component: "cloudflare_worker",
        worker: "trade-signal-lab",
        request_id: edgeRequestId,
        observed_at: new Date().toISOString(),
        proxy_origin_configured: Boolean(ORIGIN),
      }, {
        status: 200,
        headers: {
          "cache-control": "no-store",
          "x-tsl-edge-gateway": "cloudflare",
          "x-tsl-request-id": edgeRequestId,
          "x-tsl-upstream-status": "not_probed",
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
