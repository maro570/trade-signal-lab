import fs from "node:fs";

const BLITZ_URL = "https://mcp.blitz.cloud/mcp";
const CIRCLECI_API = "https://circleci.com/api/v2";
const PROJECT_SLUG = "gh/maro570/trade-signal-lab";
const TIMEOUT_MS = 20_000;

function requiredEnv(name) {
  const value = process.env[name];
  if (!value || !value.trim()) {
    throw new Error(`Missing CircleCI project environment variable: ${name}`);
  }
  return value.trim();
}

async function fetchWithTimeout(url, options = {}) {
  return fetch(url, {
    ...options,
    signal: AbortSignal.timeout(TIMEOUT_MS),
  });
}

function parseMcpBody(body, expectedId) {
  if (!body.trim()) return null;

  const candidates = [];
  try {
    candidates.push(JSON.parse(body));
  } catch {
    let data = [];
    for (const line of body.split(/\r?\n/)) {
      if (line.startsWith("data:")) {
        data.push(line.slice(5).trim());
      } else if (!line.trim() && data.length) {
        const joined = data.join("\n");
        data = [];
        try { candidates.push(JSON.parse(joined)); } catch { /* ignore non-JSON event */ }
      }
    }
    if (data.length) {
      try { candidates.push(JSON.parse(data.join("\n"))); } catch { /* ignore */ }
    }
  }

  const message = candidates.find(item =>
    item && (expectedId === undefined || item.id === expectedId)
  ) || candidates.at(-1);

  if (!message) throw new Error("Blitz MCP returned no readable JSON-RPC response.");
  if (message.error) {
    throw new Error(`Blitz MCP JSON-RPC error: ${message.error.message || "request failed"}`);
  }
  return message.result ?? null;
}

async function main() {
  const blitzKey = requiredEnv("BLITZ_MCP_API_KEY");
  const circleToken = requiredEnv("CIRCLECI_TOKEN");
  const report = [
    "# Trade Signal Lab — secure bridge audit",
    "",
    `- Timestamp (UTC): ${new Date().toISOString()}`,
    "- Mode: read-only discovery; no deploy, config mutation, or trading action.",
    "",
  ];

  const commonHeaders = {
    Authorization: `Bearer ${blitzKey}`,
    "Content-Type": "application/json",
    Accept: "application/json, text/event-stream",
  };
  let sessionId;
  let requestId = 1;

  async function mcpCall(payload, expectedId) {
    const headers = { ...commonHeaders };
    if (sessionId) headers["mcp-session-id"] = sessionId;
    if (payload.method !== "initialize") headers["MCP-Protocol-Version"] = "2025-03-26";
    const response = await fetchWithTimeout(BLITZ_URL, {
      method: "POST",
      headers,
      body: JSON.stringify(payload),
    });
    if (!response.ok) {
      throw new Error(`Blitz MCP HTTP ${response.status} for ${payload.method}`);
    }
    sessionId = response.headers.get("mcp-session-id") || sessionId;
    return parseMcpBody(await response.text(), expectedId);
  }

  const initialized = await mcpCall({
    jsonrpc: "2.0",
    id: requestId++,
    method: "initialize",
    params: {
      protocolVersion: "2025-03-26",
      capabilities: {},
      clientInfo: { name: "trade-signal-lab-circleci-bridge", version: "1.0.0" },
    },
  }, requestId - 1);

  await mcpCall({
    jsonrpc: "2.0",
    method: "notifications/initialized",
  });

  let cursor;
  const toolNames = [];
  do {
    const params = cursor ? { cursor } : {};
    const page = await mcpCall({
      jsonrpc: "2.0",
      id: requestId++,
      method: "tools/list",
      params,
    }, requestId - 1);
    for (const tool of page?.tools || []) {
      if (typeof tool.name === "string") toolNames.push(tool.name);
    }
    cursor = page?.nextCursor;
  } while (cursor && toolNames.length < 500);

  report.push("## Blitz MCP");
  report.push("- Authentication: successful.");
  report.push(`- Protocol: ${initialized?.protocolVersion || "negotiated"}.`);
  report.push(`- Discovered tools: ${toolNames.length}.`);
  report.push("- Tool names:");
  for (const name of toolNames.sort()) report.push(`  - ${name}`);
  report.push("");

  const meResponse = await fetchWithTimeout(`${CIRCLECI_API}/me`, {
    headers: {
      Authorization: `Bearer ${circleToken}`,
      Accept: "application/json",
    },
  });
  if (!meResponse.ok) throw new Error(`CircleCI API /me HTTP ${meResponse.status}`);
  const me = await meResponse.json();

  const pipelinesResponse = await fetchWithTimeout(
    `${CIRCLECI_API}/project/${PROJECT_SLUG}/pipeline?branch=main`,
    {
      headers: {
        Authorization: `Bearer ${circleToken}`,
        Accept: "application/json",
      },
    },
  );
  if (!pipelinesResponse.ok) {
    throw new Error(`CircleCI pipeline API HTTP ${pipelinesResponse.status}`);
  }
  const pipelineData = await pipelinesResponse.json();
  const pipelines = pipelineData.items || [];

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
