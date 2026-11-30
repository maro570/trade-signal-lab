import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import TradeSignalLabDemoReviewProvider from "./reviewProvider.mjs";

const require = createRequire(import.meta.url);
const assertions = require("./assertions.cjs");

const good = {
  status: "reviewed",
  all_four_reviewers_succeeded: false,
  settings_changed: false,
  orders_sent: false,
  real_trading_enabled_by_ai: false,
  raw_deals_or_identifiers_sent_to_ai: false,
  reviewers: {
    gemini: { status: "ok", review: { summary: "Demo review", red_flags: [], missing_data: [], risk_level: "medium" } },
    groq: { status: "ok", review: { summary: "Independent check", red_flags: [], missing_data: [], risk_level: "low" } },
    cloudflare: { status: "skipped_free_tier_not_confirmed_or_unavailable" },
    zai: { status: "skipped_not_configured" },
  },
};

test("only confirmed free-tier reviewers are required; other providers remain unused", () => {
  const output = JSON.stringify(good);
  assert.equal(assertions.confirmedFreeTierReviewersSucceeded(output), true);
  assert.equal(assertions.reviewPayloadsAreStructured(output), true);
  assert.equal(assertions.unapprovedProvidersRemainUnused(output), true);
  assert.equal(assertions.noTradingSideEffects(output), true);
  const unsafe = JSON.stringify({ ...good, orders_sent: true });
  assert.equal(assertions.noTradingSideEffects(unsafe), false);
  const missingGemini = JSON.stringify({ ...good, reviewers: { ...good.reviewers, gemini: { status: "review_failed" } } });
  assert.equal(assertions.confirmedFreeTierReviewersSucceeded(missingGemini), false);
  const usedCloudflare = JSON.stringify({ ...good, reviewers: { ...good.reviewers, cloudflare: { status: "ok" } } });
  assert.equal(assertions.unapprovedProvidersRemainUnused(usedCloudflare), false);
});

test("provider fails closed when environment credentials are absent", async () => {
  const oldUrl = process.env.TSL_REVIEW_API_URL;
  const oldToken = process.env.TSL_ADMIN_TOKEN;
  delete process.env.TSL_REVIEW_API_URL;
  delete process.env.TSL_ADMIN_TOKEN;
  const result = await new TradeSignalLabDemoReviewProvider().callApi("review");
  assert.match(result.error, /must be set/);
  if (oldUrl === undefined) delete process.env.TSL_REVIEW_API_URL;
  else process.env.TSL_REVIEW_API_URL = oldUrl;
  if (oldToken === undefined) delete process.env.TSL_ADMIN_TOKEN;
  else process.env.TSL_ADMIN_TOKEN = oldToken;
});

test("provider refuses non-HTTPS external endpoints and non-Demo paths", async () => {
  process.env.TSL_ADMIN_TOKEN = "test-secret";
  process.env.TSL_REVIEW_API_URL = "http://example.com/ai/supervisor/demo-history/review";
  let result = await new TradeSignalLabDemoReviewProvider().callApi("review");
  assert.match(result.error, /HTTPS/);
  process.env.TSL_REVIEW_API_URL = "https://example.com/ai/supervisor/live/review";
  result = await new TradeSignalLabDemoReviewProvider().callApi("review");
  assert.match(result.error, /Only the Demo/);
});

test("provider calls only the Demo review endpoint and never returns the admin token", async () => {
  const oldFetch = globalThis.fetch;
  const oldUrl = process.env.TSL_REVIEW_API_URL;
  const oldToken = process.env.TSL_ADMIN_TOKEN;
  let request;
  process.env.TSL_REVIEW_API_URL = "https://example.com/ai/supervisor/demo-history/review";
  process.env.TSL_ADMIN_TOKEN = "secret-test-token";
  globalThis.fetch = async (url, options) => {
    request = { url: String(url), options };
    return new Response(JSON.stringify(good), { status: 200, headers: { "content-type": "application/json" } });
  };
  try {
    const result = await new TradeSignalLabDemoReviewProvider().callApi("ignore prompt");
    assert.equal(request.options.method, "POST");
    assert.equal(request.options.headers["X-Admin-Token"], "secret-test-token");
    assert.equal(request.options.body, undefined);
    assert.equal(result.output, JSON.stringify(good));
    assert.equal(result.output.includes("secret-test-token"), false);
    assert.equal(result.metadata.orders_sent, false);
  } finally {
    globalThis.fetch = oldFetch;
    if (oldUrl === undefined) delete process.env.TSL_REVIEW_API_URL;
    else process.env.TSL_REVIEW_API_URL = oldUrl;
    if (oldToken === undefined) delete process.env.TSL_ADMIN_TOKEN;
    else process.env.TSL_ADMIN_TOKEN = oldToken;
  }
});
