/**
 * Dead-man watchdog for the trading app, as a Cloudflare Worker on a Cron Trigger.
 *
 * The rule that shaped this file: the watcher must not live inside the thing it watches. A
 * heartbeat written by the app, or a loop inside its container, dies with the app and reports
 * nothing. This Worker runs on Cloudflare's edge, reaches the app over its public URL, and
 * alerts on a real event only:
 *
 *   1. the app does not answer its status route;
 *   2. the session reports armed but has produced no cycle for STALE_MINUTES;
 *   3. the daily loss guard has tripped, or could not verify the account.
 *
 * It says nothing when everything is fine.
 *
 * Bindings and variables (see README.md):
 *   BASE_URL            plain var, e.g. https://bakar.prod.page
 *   TSL_API_TOKEN       secret
 *   ALERT_WEBHOOK       secret, a URL that accepts a JSON POST (optional if Telegram is set)
 *   TELEGRAM_BOT_TOKEN  secret, optional
 *   TELEGRAM_CHAT_ID    secret, optional
 *   DEADMAN_KV          optional KV namespace: with it, alerts fire on transitions only
 */

const STALE_MINUTES = 30;

async function readJson(url, token) {
  const response = await fetch(url, {
    headers: { Authorization: `Bearer ${token}` },
    cf: { cacheTtl: 0 },
  });
  if (!response.ok) {
    throw new Error(`http_${response.status}`);
  }
  return response.json();
}

function minutesSince(iso) {
  const then = Date.parse(iso);
  if (Number.isNaN(then)) return null;
  return (Date.now() - then) / 60000;
}

export async function collect(env) {
  const base = (env.BASE_URL || "https://bakar.prod.page").replace(/\/$/, "");
  const alarms = [];
  let auto;
  try {
    auto = await readJson(`${base}/exness/live/auto/status`, env.TSL_API_TOKEN);
  } catch (error) {
    return [`The app did not answer /exness/live/auto/status (${error.message}).`];
  }
  const armed = Boolean(auto.armed);
  const lastRun = auto.last_run_at || "";
  if (armed && lastRun) {
    const age = minutesSince(lastRun);
    if (age === null) {
      alarms.push(`last_run_at is unreadable: ${JSON.stringify(lastRun)}`);
    } else if (age > STALE_MINUTES) {
      alarms.push(`An armed session has produced no cycle for ${Math.round(age)} minutes.`);
    }
  } else if (armed) {
    alarms.push("The session reports armed but has never recorded a cycle.");
  }
  try {
    const live = await readJson(`${base}/exness/live/status`, env.TSL_API_TOKEN);
    const guard = live.daily_loss_guard || {};
    if (guard.breached) {
      alarms.push("The daily loss guard has tripped; the book is stopped for the day.");
    }
    if (String(guard.status || "").toLowerCase() === "failed") {
      alarms.push(`The daily loss guard could not verify the account: ${String(guard.reason || "").slice(0, 160)}`);
    }
  } catch (error) {
    alarms.push(`The live status could not be read (${error.message}).`);
  }
  return alarms;
}

async function deliver(env, text) {
  const payload = { text, source: "deadman-worker", at: new Date().toISOString() };
  if (env.TELEGRAM_BOT_TOKEN && env.TELEGRAM_CHAT_ID) {
    const response = await fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/sendMessage`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ chat_id: env.TELEGRAM_CHAT_ID, text }),
    });
    return response.ok;
  }
  if (env.ALERT_WEBHOOK) {
    const response = await fetch(env.ALERT_WEBHOOK, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(payload),
    });
    return response.ok;
  }
  return false;
}

/** True when this run should alert: always without KV, on a transition with it. */
async function shouldAlert(env, alarming) {
  if (!env.DEADMAN_KV) return alarming;
  const previous = await env.DEADMAN_KV.get("state");
  await env.DEADMAN_KV.put("state", alarming ? "alarming" : "ok");
  return alarming && previous !== "alarming";
}

export default {
  async scheduled(event, env, ctx) {
    ctx.waitUntil(run(env));
  },
  async fetch(request, env) {
    // A manual run, for testing the wiring without waiting for the cron.
    const result = await run(env);
    return new Response(JSON.stringify(result, null, 2), {
      headers: { "content-type": "application/json" },
    });
  },
};

async function run(env) {
  const alarms = await collect(env);
  const alarming = alarms.length > 0;
  let delivered = false;
  if (await shouldAlert(env, alarming)) {
    const text = ["dead-man: the trading app needs attention", "", ...alarms].join("\n");
    delivered = await deliver(env, text);
  }
  return { alarming, alarms, delivered };
}
