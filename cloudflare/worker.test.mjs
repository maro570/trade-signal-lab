import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

const source = await readFile(new URL("./worker.js", import.meta.url), "utf8");
const { default: worker } = await import(
  `data:text/javascript;base64,${Buffer.from(source).toString("base64")}`
);

const callerToken = "caller-token-for-tests-0123456789";
const blitzToken = "blitz-upstream-secret-for-tests";

function request(path = "/blitz-mcp", options = {}) {
  return new Request(`https://worker.test${path}`, options);
}

test("Blitz MCP proxy enforces auth, bounds input, and keeps upstream secret server-side", async () => {
  const originalFetch = globalThis.fetch;
  let upstreamRequest;
  globalThis.fetch = async (input) => {
    upstreamRequest = input;
    return Response.json({ jsonrpc: "2.0", id: 1, result: { ok: true } }, { status: 200 });
  };

  try {
    const env = { TSL_CONTROL_TOKEN: callerToken, BLITZ_API_TOKEN: blitzToken };

    const methodRejected = await worker.fetch(request("/blitz-mcp", { method: "GET" }), env);
    assert.equal(methodRejected.status, 405);

    const notConfigured = await worker.fetch(
      request("/blitz-mcp", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: "{}",
      }),
      { BLITZ_API_TOKEN: blitzToken },
    );
    assert.equal(notConfigured.status, 503);

    const unauthorized = await worker.fetch(
      request("/blitz-mcp", {
        method: "POST",
        headers: {
          authorization: "Bearer wrong-token",
          "content-type": "application/json",
        },
        body: "{}",
      }),
      env,
    );
    assert.equal(unauthorized.status, 401);

    const sameLengthWrongToken = await worker.fetch(
      request("/blitz-mcp", {
        method: "POST",
        headers: {
          authorization: `Bearer ${"x".repeat(callerToken.length)}`,
          "content-type": "application/json",
        },
        body: "{}",
      }),
      env,
    );
    assert.equal(sameLengthWrongToken.status, 401);

    const wrongType = await worker.fetch(
      request("/blitz-mcp", {
        method: "POST",
        headers: {
          authorization: `Bearer ${callerToken}`,
          "content-type": "text/plain",
        },
        body: "{}",
      }),
      env,
    );
    assert.equal(wrongType.status, 415);

    const tooLarge = await worker.fetch(
      request("/blitz-mcp", {
        method: "POST",
        headers: {
          authorization: `Bearer ${callerToken}`,
          "content-type": "application/json",
        },
        body: new Uint8Array(256 * 1024 + 1),
      }),
      env,
    );
    assert.equal(tooLarge.status, 413);

    const payload = JSON.stringify({
      jsonrpc: "2.0",
      id: 7,
      method: "initialize",
      params: { protocolVersion: "2025-03-26", capabilities: {}, clientInfo: { name: "test", version: "1" } },
    });
    const accepted = await worker.fetch(
      request("/blitz-mcp", {
        method: "POST",
        headers: {
          authorization: `Bearer ${callerToken}`,
          "content-type": "application/json",
          accept: "application/json, text/event-stream",
          "mcp-protocol-version": "2025-03-26",
        },
        body: payload,
      }),
      env,
    );

    assert.equal(accepted.status, 200);
    assert.equal(upstreamRequest.url, "https://mcp.blitz.cloud/mcp");
    assert.equal(upstreamRequest.headers.get("authorization"), `Bearer ${blitzToken}`);
    assert.notEqual(upstreamRequest.headers.get("authorization"), `Bearer ${callerToken}`);
    assert.equal(upstreamRequest.headers.get("mcp-protocol-version"), "2025-03-26");
    assert.equal(await upstreamRequest.text(), payload);
    assert.equal(accepted.headers.get("cache-control"), "no-store");
  } finally {
    globalThis.fetch = originalFetch;
  }
});


test("Blitz MCP proxy accepts the deployed TSL_API_TOKEN binding", async () => {
  const originalFetch = globalThis.fetch;
  let upstreamCalled = false;
  globalThis.fetch = async () => {
    upstreamCalled = true;
    return Response.json({ jsonrpc: "2.0", id: 1, result: { ok: true } }, { status: 200 });
  };
  try {
    const response = await worker.fetch(
      request("/blitz-mcp", {
        method: "POST",
        headers: {
          authorization: `Bearer ${callerToken}`,
          "content-type": "application/json",
        },
        body: "{}",
      }),
      { TSL_API_TOKEN: callerToken, BLITZ_API_TOKEN: blitzToken },
    );
    assert.equal(response.status, 200);
    assert.equal(upstreamCalled, true);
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
    const response = await worker.fetch(request("/__tsl/edge-health"), {});
    const payload = await response.json();
    assert.equal(response.status, 200);
    assert.equal(requestedUrl, "https://bakar.prod.page/health");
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
    const response = await worker.fetch(request("/__tsl/edge-health"), {});
    const payload = await response.json();
    assert.equal(response.status, 200);
    assert.equal(payload.upstream_application_probed, true);
    assert.equal(payload.upstream_ok, false);
    assert.equal(payload.upstream_status, 503);
  } finally {
    globalThis.fetch = originalFetch;
  }
});
