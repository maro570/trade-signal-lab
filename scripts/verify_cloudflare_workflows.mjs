import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const config = JSON.parse(readFileSync("wrangler.jsonc", "utf8"));
assert.equal(config.compatibility_date, "2026-12-14");
assert.equal(config.observability?.redactQueryString, true);
assert.equal(config.observability?.logs?.enabled, true);
assert.equal(config.observability?.logs?.persist, true);
assert.equal(config.observability?.traces?.enabled, true);
assert.equal(config.observability?.traces?.persist, true);
assert.equal(config.observability?.traces?.headSamplingRate, 0.05);

const deploy = readFileSync(".github/workflows/cloudflare-worker-deploy.yml", "utf8");
assert.ok(deploy.includes("workflow_dispatch"));
assert.ok(deploy.includes("if: inputs.confirm_deploy == 'DEPLOY'"));
assert.ok(deploy.includes("wrangler@4 deploy --dry-run"));
assert.match(deploy, /^\s*run:\s*npx\s+--yes\s+wrangler@4\s+deploy\s*$/m);
assert.doesNotMatch(deploy, /--compatibility-date\s+2026-12-06/);

const check = readFileSync(".github/workflows/secure-server-connection-check.yml", "utf8");
assert.ok(check.includes("TSL_CONTROL_TOKEN"));
assert.ok(check.includes("/__tsl/edge-health"));
assert.ok(check.includes("upstream_ok"));
assert.ok(check.includes("https://trade-signal-lab.maroahmed570.workers.dev/blitz-mcp"));
for (const name of ["tsl_health", "tsl_supervisor_status", "tsl_local_ai_status", "tsl_recent_events"]) {
  assert.ok(check.includes(name));
}
assert.doesNotMatch(check, /circleci|CIRCLECI_TOKEN|mcp\.blitz\.cloud|BLITZ_MCP_API_KEY/i);
assert.doesNotMatch(check, /place_order|execute_trade/i);

console.log("Cloudflare deployment, observability, and read-only server connection contracts are valid.");
}