import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const config = JSON.parse(readFileSync("wrangler.jsonc", "utf8"));
assert.equal(config.compatibility_date, "2026-12-14");
assert.equal(config.observability.redactQueryString, true);
assert.equal(config.observability.headSamplingRate, 0.05);
assert.equal(config.observability.logs.enabled, true);
assert.equal(config.observability.logs.persist, true);
assert.equal(config.observability.logs.headSamplingRate, 0.05);
assert.equal(config.observability.traces.enabled, true);
assert.equal(config.observability.traces.persist, true);
assert.equal(config.observability.traces.headSamplingRate, 0.05);

const deploy = readFileSync(".github/workflows/cloudflare-worker-deploy.yml", "utf8");
assert.ok(deploy.includes("workflow_dispatch"));
assert.ok(deploy.includes("if: inputs.confirm_deploy == 'DEPLOY'"));
assert.ok(deploy.includes("wrangler@4 deploy --dry-run"));
assert.ok(deploy.includes("run: npx --yes wrangler@4 deploy"));

const check = readFileSync(".github/workflows/secure-server-connection-check.yml", "utf8");
for (const required of [
  "TSL_CONTROL_TOKEN",
  "/__tsl/edge-health",
  "upstream_ok",
  "TSL_PUBLIC_EDGE_URL",
  "TSL_PUBLIC_EDGE_ALLOWED_HOSTS",
  "tsl_health",
  "tsl_supervisor_status",
  "tsl_local_ai_status",
  "tsl_recent_events"
]) assert.ok(check.includes(required), "Missing server diagnostic contract: " + required);
assert.ok(check.includes("NOT VERIFIED"));
assert.ok(!check.toLowerCase().includes("circleci"));
assert.ok(!check.includes("BLITZ_MCP_API_KEY"));
assert.ok(!check.includes("mcp.blitz.cloud"));
assert.ok(!check.includes("place_order"));
assert.ok(!check.includes("execute_trade"));

console.log("GitHub-only deployment, observability, and server diagnostics contracts are valid.");