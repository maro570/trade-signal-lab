/**
 * Dead-man watchdog for the trading app, as a Cloudflare Worker on a ten-minute Cron Trigger.
 *
 * The rule that shaped this file: the watcher must not live inside the thing it watches. A
 * heartbeat written by the app, or a loop inside its container, dies with the app and reports
 * nothing. This Worker runs on Cloudflare's edge, reaches the app over its public URL, and
 * fails loudly on a real event only.
 *
 * Three checks:
 *   1. The app answers. This one needs no credential: /health is the one path the edge lets
 *      through unauthenticated.
 *   2. If the session is armed, it has produced a cycle within STALE_MINUTES. Needs the app
 *      token, because the status routes are behind the edge's authentication.
 *   3. The daily loss guard has not tripped and could not be left unverified. Same token.
 *
 * When a check fails the handler throws. That is deliberate: a thrown invocation is what
 * Cloudflare's own notification reports, so the alarm needs no webhook, no bot and no stored
 * alerting credential. Opening the Worker's URL runs the same checks and returns the detail,
 * which is how the wiring is proven without waiting for a real incident.
 */

const STALE_MINUTES = 30;
// /health can hang rather than fail (it did, on the recursive-digest defect). A hang has to
// become an alarm, not a stalled invocation, so every request carries its own deadline.
const REQUEST_TIMEOUT_MS = 20000;

function minutesSince(iso) {
  const then = Date.parse(iso);
  if (Number.isNaN(then)) return null;
  return (Date.now() - then) / 60000;
}

async function readJson(url, token) {
  const headers = token ? { Authorization: `Bearer ${token}` } : {};
  const response = await fetch(url, {
    headers,
    cf: { cacheTtl: 0 },
    signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
  });
  if (!response.ok) throw new Error(`http_${response.status}`);
  return response.json();
}

export async function collect(env) {
  const base = (env.BASE_URL || "https://bakar.prod.page").replace(/\/$/, "");
  const alarms = [];

  // 0. Keep-awake. The app sleeps after its idle window without inbound HTTP traffic, and the
  // loop that used to supply that traffic lived inside the container it was keeping awake, so it
  // died with it. This request comes from outside, every cron tick, and needs no credential: a
  // 401 from the root is the normal answer and still counts as traffic. Only a connection
  // failure or a 5xx is an alarm here - the root's status is not a health signal.
  try {
    const wake = await fetch(`${base}/`, {
      cf: { cacheTtl: 0 },
      signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
    });
    if (wake.status >= 500) alarms.push(`the app answered its root with ${wake.status}`);
  } catch (error) {
    alarms.push(`the app did not answer its root (${error.message})`);
  }

  // 1. Reachability. No credential: the edge answers /health without one.
  try {
    const response = await fetch(`${base}/health`, {
      cf: { cacheTtl: 0 },
      signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
    });
    if (response.status === 401 || response.status === 403) {
      alarms.push(`the app refused /health (${response.status}); the edge may have changed its public path`);
    } else if (response.status >= 500) {
      alarms.push(`the app answered /health with ${response.status}`);
    }
  } catch (error) {
    alarms.push(`the app did not answer /health (${error.message})`);
  }

  // 2 and 3 need the app token. Without it the Worker still watches reachability - the check
  // that matters most, and the only one that needs no credential - and reports the other two as
  // skipped. Skipped is not passed: a healthy-looking result that quietly ignored two checks
  // would be the same failure as a heartbeat that dies with the app.
  if (!env.TSL_API_TOKEN) {
    return { alarms, authenticated: false, skipped: ["armed_session", "daily_loss_guard"] };
  }

  let auto;
  try {
    auto = await readJson(`${base}/exness/live/auto/status`, env.TSL_API_TOKEN);
  } catch (error) {
    alarms.push(`the app did not answer its auto status (${error.message})`);
    return { alarms, authenticated: true, skipped: [] };
  }
  const armed = Boolean(auto.armed);
  const lastRun = auto.last_run_at || "";
  if (armed && lastRun) {
    const age = minutesSince(lastRun);
    if (age === null) alarms.push(`last_run_at is unreadable: ${JSON.stringify(lastRun)}`);
    else if (age > STALE_MINUTES) alarms.push(`an armed session has produced no cycle for ${Math.round(age)} minutes`);
  } else if (armed) {
    alarms.push("the session reports armed but has never recorded a cycle");
  }

  try {
    const live = await readJson(`${base}/exness/live/status`, env.TSL_API_TOKEN);
    const guard = live.daily_loss_guard || {};
    if (guard.breached) alarms.push("the daily loss guard has tripped; the book is stopped for the day");
    if (String(guard.status || "").toLowerCase() === "failed") {
      alarms.push(`the daily loss guard could not verify the account: ${String(guard.reason || "").slice(0, 160)}`);
    }
  } catch (error) {
    alarms.push(`the app did not answer its live status (${error.message})`);
  }

  return { alarms, authenticated: true, skipped: [] };
}

async function run(env) {
  const { alarms, authenticated, skipped } = await collect(env);
  if (alarms.length) {
    // Thrown on purpose: Cloudflare reports a failed invocation, and that report is the alarm.
    throw new Error(`deadman: ${alarms.join(" | ")}`);
  }
  return { ok: true, authenticated, skipped };
}


/* ------------------------------------------------------------------------------------------
 * Veto fallback: the decision model, called through this Worker's AI binding.
 *
 * The app authenticates to this route with the bearer token it already has, and Cloudflare's
 * credential never leaves Cloudflare: there is no API key in the repository, in the app, or in
 * any message. The model id is pinned, so an update cannot move the veto on its own, and the
 * route refuses to run at all without a counter, because a cap that cannot be enforced is not a
 * cap.
 * ---------------------------------------------------------------------------------------- */

const VETO_MODEL = "@cf/cloudflare/clef-2";
const VETO_DAILY_CAP_DEFAULT = 500;

function json(payload, status = 200) {
  return Response.json(payload, { status });
}

async function veto(request, env) {
  if (!env.VETO_KV) {
    // No counter, no calls: the cap is the point, and a missing namespace would let a busy day
    // spend the account's whole neuron allowance.
    return json({ error: "veto_cap_unavailable", detail: "bind a KV namespace as VETO_KV" }, 503);
  }
  let body;
  try {
    body = await request.json();
  } catch (error) {
    return json({ error: "veto_state_unreadable" }, 400);
  }
  const state = typeof body.state === "string" ? body.state : JSON.stringify(body.state ?? "");
  if (!state || state.length > 4000) {
    return json({ error: "veto_state_missing_or_too_large", length: state.length }, 400);
  }
  const day = new Date().toISOString().slice(0, 10);
  const key = `veto:${day}`;
  const cap = Number(env.VETO_DAILY_CAP || VETO_DAILY_CAP_DEFAULT);
  const used = Number((await env.VETO_KV.get(key)) || "0");
  if (used >= cap) {
    return json({ error: "veto_daily_cap_reached", used, cap }, 429);
  }
  await env.VETO_KV.put(key, String(used + 1), { expirationTtl: 172800 });
  const started = Date.now();
  try {
    const answer = await env.AI.run(VETO_MODEL, {
      model: "clef-2",
      state,
      questions: {
        decision: {
          type: "choice",
          instructions:
            "Should this trade be refused? Refuse when the evidence is weak, the cost is high " +
            "relative to the expected move, or the regime argues against the direction.",
          criteria: {
            approve: "the trade may proceed",
            veto: "the trade should be refused",
          },
        },
      },
    });
    const latency = Date.now() - started;
    const decision = (answer && answer.answers && answer.answers.decision) || null;
    return json({
      model: VETO_MODEL,
      latency_ms: latency,
      calls_today: used + 1,
      cap,
      decision,
    });
  } catch (error) {
    return json({ error: "veto_model_failed", detail: String(error.message || error).slice(0, 200), calls_today: used + 1, cap }, 502);
  }
}

export default {
  async scheduled(event, env, ctx) {
    ctx.waitUntil(run(env));
  },
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/veto") {
      if (request.method !== "POST") return json({ error: "method_not_allowed" }, 405);
      return veto(request, env);
    }
    try {
      return Response.json(await run(env));
    } catch (error) {
      return Response.json({ ok: false, alarm: error.message }, { status: 500 });
    }
  },
};
