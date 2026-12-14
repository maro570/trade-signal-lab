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
assert.match(deploy, /^\\s*run:\\s*npx\\s+--yes\\s+wrangler@4\\s+deploy\\s*$/m);
assert.doesNotMatch(deploy, /--compatibility-date\\s+2026-12-06/);

const githubBridge = readFileSync(".github/workflows/secure-blitz-circleci-bridge.yml", "utf8");
const circle = readFileSync(".circleci/config.yml", "utf8");
const circleScript = readFileSync("scripts/secure_blitz_circleci_bridge.mjs", "utf8");
assert.ok(githubBridge.includes("TSL_CONTROL_TOKEN"));
assert.ok(githubBridge.includes("https://trade-signal-lab.maroahmed570.workers.dev/blitz-mcp"));
assert.ok(!githubBridge.includes("mcp.blitz.cloud"));
assert.ok(!githubBridge.includes("BLITZ_MCP_API_KEY"));
assert.ok(!githubBridge.includes("tools/call"));
assert.ok(circle.includes("run_secure_bridge"));
assert.ok(circle.includes("wrangler@4 deploy --dry-run"));
assert.doesNotMatch(circle, /--compatibility-date\\s+2026-12-06/);
assert.ok(circleScript.includes("TSL_CONTROL_TOKEN"));
assert.ok(circleScript.includes("https://trade-signal-lab.maroahmed570.workers.dev/blitz-mcp"));
assert.ok(!circleScript.includes("mcp.blitz.cloud"));
assert.ok(!circleScript.includes("BLITZ_MCP_API_KEY"));
assert.ok(!circleScript.includes("tools/call"));

console.log("Cloudflare and CircleCI deployment, observability, and read-only bridge contracts are valid.");
