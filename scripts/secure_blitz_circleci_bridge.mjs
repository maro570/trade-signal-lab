import fs from "node:fs";

const MCP_URL = "https://trade-signal-lab.maroahmed570.workers.dev/blitz-mcp";
const CIRCLECI_API = "https://circleci.com/api/v2";
const PROJECT_SLUG = "gh/maro570/trade-signal-lab";
const TIMEOUT_MS = 20_000;
const ALLOWED_TOOLS = [
  "tsl_health",
  "tsl_supervisor_status",
  "tsl_local_ai_status",
  "tsl_recent_events",
];

function requiredEnv(name) {
  const value = process.env[name];
  if (!value || !value.trim()) {
    throw new Error(`Missing CircleCI project environment variable: ${name}`);
  }
  return value.trim();
}

async function fetchWithTimeout(url, options = {}) {
  return fetch(url, { ...options, signal: AbortSignal.timeout(TIMEOUT_MS) });
}

async function readJson(response, label) {
  const body = await response.text();
  if (!response.ok) throw new Error(`${label} HTTP ${response.status}`);
  if (!body.trim()) return null;
  try { return JSON.parse(body); }
  catch { throw new Error(`${label} returned invalid JSON`); }
}

async function mcpRequest(headers, payload, label) {
  const response = await fetchWithTimeout(MCP_URL, {
    method: "POST",
    headers,
    body: JSON.stringify(payload),
  });
  return readJson(response, label);
}

async function main() {
  const controlToken = requiredEnv("TSL_CONTROL_TOKEN");
  const circleToken = requiredEnv("CIRCLECI_TOKEN");
  const headers = {
    Authorization: `Bearer ${controlToken}`,
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  const report = [
    "# Trade Signal Lab — read-only control bridge audit",
    "",
    `- Timestamp (UTC): ${new Date().toISOString()}`,
    "- Mode: read-only discovery; no deployment, configuration mutation, or trading action.",
    "",
  ];

  const initialized = await mcpRequest(headers, {
    jsonrpc: "2.0",
    id: 1,
    method: "initialize",
    params: {
      protocolVersion: "2025-03-26",
      capabilities: {},
      clientInfo: { name: "trade-signal-lab-circleci-readonly", version: "1.0.0" },
    },
  }, "Cloudflare MCP initialize");
  if (initialized?.error) {
    throw new Error(`Cloudflare MCP initialize JSON-RPC error: ${initialized.error.message || "request failed"}`);
  }
  if (!initialized?.result?.serverInfo?.name) {
    throw new Error("Read-only MCP initialization was incomplete");
  }

  const notification = await fetchWithTimeout(MCP_URL, {
    method: "POST",
    headers,
    body: JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized" }),
  });
  if (notification.status !== 202) {
    throw new Error(`MCP initialized notification HTTP ${notification.status}`);
  }

  const toolNames = [];
  const seenCursors = new Set();
  let cursor;
  for (let pageNumber = 0; pageNumber < 20; pageNumber += 1) {
    const params = cursor ? { cursor } : {};
    const listed = await mcpRequest(headers, {
      jsonrpc: "2.0", id: pageNumber + 2, method: "tools/list", params,
    }, "Cloudflare MCP tools/list");
    if (listed?.error) {
      throw new Error(`Cloudflare MCP tools/list JSON-RPC error: ${listed.error.message || "request failed"}`);
    }
    if (!Array.isArray(listed?.result?.tools)) {
      throw new Error("Cloudflare MCP tools/list returned no tools array");
    }
    for (const tool of listed.result.tools) {
      if (typeof tool?.name !== "string" || !tool.name) {
        throw new Error("Cloudflare MCP tools/list returned an invalid tool name");
      }
      toolNames.push(tool.name);
    }
    const nextCursor = listed.result.nextCursor;
    if (!nextCursor) break;
    if (seenCursors.has(nextCursor)) throw new Error("Cloudflare MCP tools/list repeated a pagination cursor");
    seenCursors.add(nextCursor);
    cursor = nextCursor;
    if (pageNumber === 19) throw new Error("Cloudflare MCP tools/list exceeded the 20-page safety limit");
  }
  toolNames.sort();
  if (toolNames.length !== ALLOWED_TOOLS.length ||
      ALLOWED_TOOLS.slice().sort().some((name, index) => name !== toolNames[index])) {
    throw new Error("Cloudflare MCP tool allowlist did not match the four approved read-only tools");
  }

  report.push("## Cloudflare read-only MCP");
  report.push("- Authentication: successful.");
  report.push(`- Protocol: ${initialized.result.protocolVersion || "negotiated"}.`);
  report.push("- Approved tools only:");
  for (const name of toolNames) report.push(`  - ${name}`);
  report.push("");

  const meResponse = await fetchWithTimeout(`${CIRCLECI_API}/me`, {
    headers: { Authorization: `Bearer ${circleToken}`, Accept: "application/json" },
  });
  const me = await readJson(meResponse, "CircleCI identity");
  if (!me || typeof me !== "object") throw new Error("CircleCI identity response was empty or invalid");

  const pipelineResponse = await fetchWithTimeout(
    `${CIRCLECI_API}/project/${PROJECT_SLUG}/pipeline?branch=main`,
    { headers: { Authorization: `Bearer ${circleToken}`, Accept: "application/json" } },
  );
  const pipelineData = await readJson(pipelineResponse, "CircleCI main pipeline");
  if (!pipelineData || !Array.isArray(pipelineData.items)) {
    throw new Error("CircleCI main pipeline response did not contain an items array");
  }
  const pipelines = pipelineData.items;

  report.push("## CircleCI");
  report.push("- Authentication: successful.");
  report.push(`- Account: ${me.login || me.name || "authenticated"}.`);
  report.push(`- Main-branch pipelines returned: ${pipelines.length}.`);
  for (const pipeline of pipelines.slice(0, 10)) {
    report.push(`  - #${pipeline.number ?? "n/a"} — ${pipeline.state || "unknown"} — ${pipeline.created_at || "date unavailable"}`);
  }
  report.push("");
  report.push("## Safety");
  report.push("- No MCP tools/call requests were made.");
  report.push("- No deployment, environment change, or trading endpoint was invoked.");
  report.push("- No credential values were written to logs or artifacts.");

  fs.mkdirSync("reports/secure-bridge", { recursive: true });
  fs.writeFileSync("reports/secure-bridge/report.md", report.join("\n") + "\n");
  console.log(report.join("\n"));
}

main().catch(error => {
  console.error(`Secure bridge audit failed: ${error.message}`);
  process.exitCode = 1;
});
