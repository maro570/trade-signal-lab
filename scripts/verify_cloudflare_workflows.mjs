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
assert.match(deploy, /workflow_dispatch/);
assert.match(deploy, /if: inputs\.confirm_deploy == 'DEPLOY'/);
assert.match(deploy, /wrangler@4 deploy --dry-run/);
assert.match(deploy, /wrangler@4 deploy\n/);
assert.doesNotMatch(deploy, /--compatibility-date\s+2026-12-06/);

const bridge = readFileSync(".github/workflows/secure-blitz-circleci-bridge.yml", "utf8");
assert.match(bridge, /TSL_CONTROL_TOKEN/);
assert.match(bridge, /trade-signal-lab\.maroahmed570\.workers\.dev\/blitz-mcp/);
assert.doesNotMatch(bridge, /mcp\.blitz\.cloud|BLITZ_MCP_API_KEY|tools\/call/);

console.log("Cloudflare deployment guard, observability config, and read-only diagnostics are valid.");

const circle = readFileSync(".circleci/config.yml", "utf8");
const circleScript = readFileSync("scripts/secure_blitz_circleci_bridge.mjs", "utf8");
assert.match(circle, /run_secure_bridge/);
assert.match(circle, /wrangler@4 deploy --dry-run/);
assert.doesNotMatch(circle, /--compatibility-date\\s+2026-12-06/);
assert.match(circleScript, /TSL_CONTROL_TOKEN/);
assert.match(circleScript, /trade-signal-lab\\.maroahmed570\\.workers\\.dev\\/blitz-mcp/);
assert.doesNotMatch(circleScript, /mcp\\.blitz\\.cloud|BLITZ_MCP_API_KEY|tools\\/call/);
