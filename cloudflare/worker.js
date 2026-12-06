const ORIGIN = "https://bakar.prod.page";

export default {
  async fetch(request) {
    const incoming = new URL(request.url);

    // Keep the upstream fixed: never derive an origin from user input.
    const target = new URL(incoming.pathname + incoming.search, ORIGIN);

    // Do not cache API responses: account state, journals and market data must
    // always be read from the authoritative FastAPI backend.
    const headers = new Headers(request.headers);
    headers.delete("host");
    headers.delete("cf-connecting-ip");
    headers.delete("cf-ray");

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
      responseHeaders.set("x-tsl-edge-gateway", "cloudflare");
      responseHeaders.set("cache-control", "no-store");
      return new Response(upstream.body, {
        status: upstream.status,
        statusText: upstream.statusText,
        headers: responseHeaders,
      });
    } catch {
      return Response.json(
        { status: "unavailable", component: "upstream_api", gateway: "cloudflare" },
        { status: 502, headers: { "cache-control": "no-store" } },
      );
    }
  },
};
