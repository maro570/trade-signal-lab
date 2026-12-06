const ORIGIN = "https://bakar.prod.page";

export default {
  async fetch(request) {
    const startedAt = Date.now();
    const edgeRequestId = request.headers.get("cf-ray") || crypto.randomUUID();
    const incoming = new URL(request.url);

    // Keep the upstream fixed: never derive an origin from user input.
    const target = new URL(incoming.pathname + incoming.search, ORIGIN);

    // Do not cache API responses: account state, journals and market data must
    // always be read from the authoritative FastAPI backend.
    const headers = new Headers(request.headers);
    headers.delete("host");
    headers.delete("cf-connecting-ip");
    headers.delete("cf-ray");

    // Strip hop-by-hop headers; the fetch runtime manages the upstream
    // connection independently from the incoming client connection.
    for (const name of [
      "connection",
      "keep-alive",
      "proxy-authenticate",
      "proxy-authorization",
      "te",
      "trailer",
      "transfer-encoding",
      "upgrade",
    ]) {
      headers.delete(name);
    }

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
