import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const source = readFileSync(new URL("./worker.js", import.meta.url), "utf8");
const { default: worker } = await import(
  "data:text/javascript;base64," + Buffer.from(source).toString("base64")
);
const token = "worker-control-token-" + "z".repeat(40);
const env = { TSL_CONTROL_TOKEN: token, TSL_API_TOKEN: "backend-api-token", TSL_BACKEND_ORIGIN: "https://api.example.test", TSL_BACKEND_ALLOWED_HOSTS: "api.example.test", BLITZ_API_TOKEN: "must-not-be-used" };

function request(path = "/blitz-mcp", options = {}) {
  return new Request(`https://worker.test${path}`, options);
}

function mcpRequest(body, authorization = `Bearer ${token}`) {
  return new Request("https://worker.test/blitz-mcp", {
    method: "POST",
    headers: {
      authorization,
      "content-type": "application/json",
      "cf-ray": "test-request-id",
    },
    body: JSON.stringify(body),
  });
}

test("read-only MCP rejects unauthenticated callers before contacting the backend", async () => {
  let calls = 0;
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => { calls += 1; return Response.json({}); };
  try {
    const response = await worker.fetch(mcpRequest({ jsonrpc: "2.0", id: 1, method: "tools/list" }, ""), env);
    assert.equal(response.status, 401);
    assert.equal(calls, 0);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("MCP rejects reuse of the application API token as the control token", async () => {
  const sameToken = "a".repeat(64);
  const sameTokenEnv = { ...env, TSL_API_TOKEN: sameToken, TSL_CONTROL_TOKEN: sameToken };
  const response = await worker.fetch(
    mcpRequest({ jsonrpc: "2.0", id: 7, method: "tools/list" }, "Bearer " + sameToken),
    sameTokenEnv,
  );
  assert.equal(response.status, 503);
  assert.deepEqual(await response.json(), { error: "control_gateway_not_configured" });
});

test("MCP fails closed on missing control token and rejects non-JSON requests", async () => {
  const unavailable = await worker.fetch(
    mcpRequest({ jsonrpc: "2.0", id: 2, method: "tools/list" }),
    { TSL_API_TOKEN: env.TSL_API_TOKEN, BLITZ_API_TOKEN: env.BLITZ_API_TOKEN },
  );
  assert.equal(unavailable.status, 503);
  const wrongType = await worker.fetch(
    request("/blitz-mcp", {
      method: "POST",
      headers: { authorization: `Bearer ${token}`, "content-type": "text/plain" },
      body: "{}",
    }),
    env,
  );
  assert.equal(wrongType.status, 415);
});

test("MCP accepts the canonical /mcp alias with the same allowlist", async () => {
  const response = await worker.fetch(
    request("/mcp", {
      method: "POST",
      headers: { authorization: `Bearer ${token}`, "content-type": "application/json" },
      body: JSON.stringify({ jsonrpc: "2.0", id: 3, method: "tools/list" }),
    }),
    env,
  );
  const body = await response.json();
  assert.equal(response.status, 200);
  assert.deepEqual(body.result.tools.map(tool => tool.name), [
    "tsl_health", "tsl_supervisor_status", "tsl_local_ai_status", "tsl_recent_events"
  ]);
});

test("MCP initialize advertises read-only tools", async () => {
  const response = await worker.fetch(
    mcpRequest({ jsonrpc: "2.0", id: 1, method: "initialize" }),
    env,
  );
  const body = await response.json();
  assert.equal(response.status, 200);
  assert.equal(body.result.protocolVersion, "2025-03-26");
  assert.equal(body.result.capabilities.tools !== undefined, true);
});

test("health tool calls only its fixed backend path and uses the dedicated control token", async () => {
  const originalFetch = globalThis.fetch;
  let captured;
  globalThis.fetch = async request => {
    captured = request;
    return Response.json({ status: "ok", read_only: true });
  };
  try {
    const response = await worker.fetch(
      mcpRequest({
        jsonrpc: "2.0",
        id: 7,
        method: "tools/call",
        params: { name: "tsl_health", arguments: {} },
      }),
      env,
    );
    const body = await response.json();
    assert.equal(body.result.isError, false);
    assert.equal(body.result.structuredContent.status, "ok");
    assert.equal(new URL(captured.url).pathname, "/__tsl/control/health");
    assert.equal(captured.headers.get("x-tsl-control-token"), token);
    assert.equal(captured.headers.get("authorization"), "Bearer backend-api-token");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("events tool refuses Real-account access without contacting the backend", async () => {
  const originalFetch = globalThis.fetch;
  let calls = 0;
  globalThis.fetch = async () => { calls += 1; return Response.json({}); };
  try {
    const response = await worker.fetch(
      mcpRequest({
        jsonrpc: "2.0",
        id: 8,
        method: "tools/call",
        params: { name: "tsl_recent_events", arguments: { account_mode: "real" } },
      }),
      env,
    );
    const body = await response.json();
    assert.equal(body.result.isError, true);
    assert.match(body.result.content[0].text, /system_or_demo/);
    assert.equal(calls, 0);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("unknown tools are refused", async () => {
  const response = await worker.fetch(
    mcpRequest({
      jsonrpc: "2.0",
      id: 9,
      method: "tools/call",
      params: { name: "shell_exec", arguments: { command: "whoami" } },
    }),
    env,
  );
  const body = await response.json();
  assert.equal(body.error.code, -32602);
});

test("legacy app token cannot authenticate when the dedicated control token is configured", async () => {
  const response = await worker.fetch(mcpRequest(
    { jsonrpc: "2.0", id: 11, method: "tools/list" },
    "Bearer " + env.TSL_API_TOKEN
  ), env);
  assert.equal(response.status, 401);
});

test("arbitrary MCP methods are rejected without proxying to Blitz", async () => {
  const originalFetch = globalThis.fetch;
  let calls = 0;
  globalThis.fetch = async () => { calls += 1; return Response.json({}); };
  try {
    const response = await worker.fetch(mcpRequest({
      jsonrpc: "2.0", id: 12, method: "resources/read", params: { uri: "file:///etc/passwd" }
    }), env);
    const body = await response.json();
    assert.equal(response.status, 200);
    assert.equal(body.error.code, -32601);
    assert.equal(calls, 0);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("legacy proxy path never forwards arbitrary payloads to mcp.blitz.cloud", async () => {
  const originalFetch = globalThis.fetch;
  let called = false;
  globalThis.fetch = async () => { called = true; return Response.json({}); };
  try {
    const response = await worker.fetch(mcpRequest({
      jsonrpc: "2.0", id: 13, method: "tools/call",
      params: { name: "shell_exec", arguments: { command: "id" } }
    }), env);
    const body = await response.json();
    assert.equal(body.error.code, -32602);
    assert.equal(called, false);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("edge health reports not_configured when the backend origin is missing", async () => {
  const originalFetch = globalThis.fetch;
  let calls = 0;
  globalThis.fetch = async () => { calls += 1; return Response.json({ status: "ok" }); };
  try {
    const response = await worker.fetch(request("/__tsl/edge-health"), {});
    const payload = await response.json();
    assert.equal(response.status, 503);
    assert.equal(payload.status, "not_configured");
    assert.equal(payload.proxy_origin_configured, false);
    assert.equal(payload.upstream_application_probed, false);
    assert.equal(calls, 0);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("edge health performs a bounded read-only probe of the backend /health route", async () => {
  const originalFetch = globalThis.fetch;
  let requestedUrl = "";
  globalThis.fetch = async (input) => {
    requestedUrl = String(input);
    return Response.json({ status: "ok" }, { status: 200 });
  };
  try {
    const response = await worker.fetch(request("/__tsl/edge-health"), { TSL_BACKEND_ORIGIN: "https://api.example.test", TSL_BACKEND_ALLOWED_HOSTS: "api.example.test" });
    const payload = await response.json();
    assert.equal(response.status, 200);
    assert.equal(requestedUrl, "https://api.example.test/health");
    assert.equal(payload.upstream_application_probed, true);
    assert.equal(payload.upstream_ok, true);
    assert.equal(payload.upstream_status, 200);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("edge health reports backend failure without claiming upstream health", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => Response.json({ status: "unavailable" }, { status: 503 });
  try {
    const response = await worker.fetch(request("/__tsl/edge-health"), { TSL_BACKEND_ORIGIN: "https://api.example.test", TSL_BACKEND_ALLOWED_HOSTS: "api.example.test" });
    const payload = await response.json();
    assert.equal(response.status, 503);
    assert.equal(payload.status, "degraded");
    assert.equal(payload.upstream_application_probed, true);
    assert.equal(payload.upstream_ok, false);
    assert.equal(payload.upstream_status, 503);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("research runner receives only its scoped token while Worker injects backend API auth", async () => {
  const originalFetch = globalThis.fetch;
  let captured;
  globalThis.fetch = async input => {
    captured = new Request(input);
    return Response.json({ status: "available" }, { status: 200 });
  };
  try {
    const researchEnv = {
      ...env,
      TSL_BACKEND_ORIGIN: "https://api.example.test",
      TSL_BACKEND_ALLOWED_HOSTS: "api.example.test",
    };
    const response = await worker.fetch(request("/ai/supervisor/research-snapshot", {
      headers: {
        authorization: "Bearer caller-must-not-be-forwarded",
        "x-api-key": "caller-api-key-must-not-be-forwarded",
        "x-research-worker-token": "scoped-research-worker-token",
      },
    }), researchEnv);
    assert.equal(response.status, 200);
    assert.equal(captured.headers.get("authorization"), "Bearer backend-api-token");
    assert.equal(captured.headers.get("x-api-key"), null);
    assert.equal(captured.headers.get("x-research-worker-token"), "scoped-research-worker-token");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("normal proxy requests do not receive the Worker backend API token", async () => {
  const originalFetch = globalThis.fetch;
  let captured;
  globalThis.fetch = async input => {
    captured = new Request(input);
    return Response.json({ status: "ok" }, { status: 200 });
  };
  try {
    const response = await worker.fetch(request("/health"), env);
    assert.equal(response.status, 200);
    assert.equal(captured.headers.get("authorization"), null);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("chunked request body is rejected before it is fully buffered", async () => {
  let cancelled = false;
  const stream = new ReadableStream({
    pull(controller) {
      controller.enqueue(new Uint8Array(8 * 1024));
    },
    cancel() { cancelled = true; },
  });
  const requestWithStream = new Request("https://worker.test/blitz-mcp", {
    method: "POST",
    headers: { authorization: `Bearer ${token}`, "content-type": "application/json" },
    body: stream,
    duplex: "half",
  });
  const response = await worker.fetch(requestWithStream, env);
  assert.equal(response.status, 413);
  assert.equal(cancelled, true);
});


test("backend origin is required and must be HTTPS and explicitly allowlisted", async () => {
  const originalFetch = globalThis.fetch;
  let calls = 0;
  globalThis.fetch = async () => { calls += 1; return Response.json({}); };
  try {
    const missing = await worker.fetch(
      mcpRequest({ jsonrpc: "2.0", id: 31, method: "tools/call", params: { name: "tsl_health", arguments: {} } }),
      { TSL_CONTROL_TOKEN: token, TSL_API_TOKEN: "backend-api-token" },
    );
    assert.equal((await missing.json()).result.isError, true);
    const invalidEnv = { ...env, TSL_BACKEND_ORIGIN: "http://api.example.test" };
    const invalid = await worker.fetch(
      mcpRequest({ jsonrpc: "2.0", id: 32, method: "tools/call", params: { name: "tsl_health", arguments: {} } }),
      invalidEnv,
    );
    assert.equal((await invalid.json()).result.isError, true);
    assert.equal(calls, 0);
  } finally { globalThis.fetch = originalFetch; }
});


test("proxy overwrites client supplied edge secret with configured secret", async () => {
  const originalFetch = globalThis.fetch;
  let observed = "";
  globalThis.fetch = async request => {
    observed = new Request(request).headers.get("x-tsl-edge-secret") || "";
    return new Response("ok", { status: 200 });
  };
  try {
    const response = await worker.fetch(
      request("/health", { headers: { "x-tsl-edge-secret": "attacker-value" } }),
      { TSL_BACKEND_ORIGIN: "https://api.example.test", TSL_BACKEND_ALLOWED_HOSTS: "api.example.test",
        TSL_EDGE_ORIGIN_SECRET: "s".repeat(40) },
    );
    assert.equal(response.status, 200);
    assert.equal(observed, "s".repeat(40));
  } finally { globalThis.fetch = originalFetch; }
});


test("edge health reports an unconfigured backend without throwing", async () => {
  const originalFetch = globalThis.fetch;
  let called = false;
  globalThis.fetch = async () => { called = true; throw new Error("must not probe without an origin"); };
  try {
    const response = await worker.fetch(request("/__tsl/edge-health"), {});
    const payload = await response.json();
    assert.equal(response.status, 503);
    assert.equal(payload.status, "not_configured");
    assert.equal(payload.proxy_origin_configured, false);
    assert.equal(payload.upstream_application_probed, false);
    assert.equal(payload.upstream_ok, false);
    assert.equal(payload.upstream_status, 0);
    assert.equal(called, false);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("a protocol-relative path cannot redirect the proxy to another host", async () => {
  let fetched = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input) => {
    fetched.push(String(input && input.url ? input.url : input));
    return new Response("{}", { status: 200, headers: { "content-type": "application/json" } });
  };
  try {
    const response = await worker.fetch(
      new Request("https://worker.test//evil.example/steal", { method: "GET" }), env);
    assert.equal(response.status, 400);
    assert.deepEqual(fetched, [], "nothing may be fetched from a host that is not allowlisted");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("a path that resolves inside the allowlisted origin is still proxied", async () => {
  let fetched = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input) => {
    fetched.push(String(input && input.url ? input.url : input));
    return new Response("ok", { status: 200 });
  };
  try {
    const response = await worker.fetch(
      new Request("https://worker.test/health", { method: "GET" }), env);
    assert.equal(response.status, 200);
    assert.equal(fetched.length, 1);
    assert.ok(fetched[0].startsWith("https://api.example.test/"),
      `upstream must stay on the allowlisted host, got ${fetched[0]}`);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("an origin outside the allowlist is refused before any fetch", async () => {
  let fetched = 0;
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => { fetched += 1; return new Response("{}", { status: 200 }); };
  const badEnv = { ...env, TSL_BACKEND_ORIGIN: "https://evil.example", TSL_BACKEND_ALLOWED_HOSTS: "api.example.test" };
  try {
    const response = await worker.fetch(new Request("https://worker.test/health", { method: "GET" }), badEnv);
    assert.equal(response.status, 400);
    assert.equal(fetched, 0);
  } finally {
    globalThis.fetch = originalFetch;
  }
});
