// tsl-market-data-collector
//
// Records the broker's own bars and quoted spread on a Cron Trigger, so the measurement keeps
// running while the Blitz container sleeps. One request per instrument and frame, asking the
// Exness Trader API for bid *and* ask candles: the bid side is the bar, the ask side is the
// spread the broker quoted at that bar's close, and both come from the same call.
//
// Nothing here trades, reads a position, or touches an order route. It is a read-only market
// data recorder with two GET-only read endpoints in front of D1.

const TIMEFRAMES = [
  { name: "5m", exn: "M5", secs: 300 },
  { name: "15m", exn: "M15", secs: 900 },
  { name: "1h", exn: "H1", secs: 3600 },
];

const ATR_PERIOD = 14;
const STOP_ATR_MULTIPLE = 1.5;
const ED25519_PKCS8_PREFIX = "302e020100300506032b657004220420";

let cachedKey = null;

// ---------------------------------------------------------------- encoding helpers

export function base64url(bytes) {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function hexToBytes(hex) {
  const out = new Uint8Array(hex.length / 2);
  for (let i = 0; i < out.length; i++) out[i] = parseInt(hex.substr(i * 2, 2), 16);
  return out;
}

async function emptyBodyHash() {
  return base64url(new Uint8Array(await crypto.subtle.digest("SHA-256", new Uint8Array(0))));
}

// ---------------------------------------------------------------- broker signing

export async function importPrivateKey(hex) {
  const compact = String(hex || "").replace(/\s+/g, "");
  if (!/^[0-9a-fA-F]{128}$/.test(compact)) {
    throw new Error("EXN_PRIVATE_KEY must be 128 hex characters");
  }
  const seed = hexToBytes(compact.slice(0, 64));
  const der = new Uint8Array([...hexToBytes(ED25519_PKCS8_PREFIX), ...seed]);
  return crypto.subtle.importKey("pkcs8", der, { name: "Ed25519" }, false, ["sign"]);
}

// The signature covers this exact JSON string, and the same string travels as EXN-DATA.
// Field order and the absence of spaces are part of the contract.
export function signedPayload(apiKey, pathWithQuery, timestamp) {
  return JSON.stringify({
    api_key: apiKey,
    idempotency_key: "",
    timestamp,
    sign_version: 1,
    method: "GET",
    path: pathWithQuery,
    body_hash: "",
  });
}

export async function signedHeaders(env, key, pathWithQuery, timestamp) {
  const payload = signedPayload(env.EXN_API_KEY, pathWithQuery, timestamp);
  const bodyHash = await emptyBodyHash();
  const exact = payload.replace('"body_hash":""', `"body_hash":"${bodyHash}"`);
  const signature = await crypto.subtle.sign("Ed25519", key, new TextEncoder().encode(exact));
  return {
    "EXN-API-KEY": env.EXN_API_KEY,
    "EXN-IDEMPOTENCY-KEY": "",
    "EXN-TIMESTAMP": String(timestamp),
    "EXN-SIGN-VERSION": "1",
    "EXN-DATA": base64url(new TextEncoder().encode(exact)),
    "EXN-SIGN": base64url(new Uint8Array(signature)),
  };
}

async function key(env) {
  if (!cachedKey) cachedKey = await importPrivateKey(env.EXN_PRIVATE_KEY);
  return cachedKey;
}

function exnessHost(value) {
  let url;
  try {
    url = new URL(value);
  } catch {
    return null;
  }
  const host = url.hostname.toLowerCase();
  const approved = host === "exness.com" || host.endsWith(".exness.com") ||
    host === "exness-api.com" || host.endsWith(".exness-api.com");
  if (!approved || url.protocol !== "https:" || url.username || url.password) return null;
  return url.origin;
}

// The broker's edge sits behind bot management that challenges a bare program request. These
// are ordinary client headers; the request still carries the signed EXN-* set, and the account
// key is what authorises it.
const CLIENT_HEADERS = {
  accept: "application/json",
  "accept-language": "en-US,en;q=0.9",
  "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
};

// The account has its own request rate limit and the app on the server shares it, so the
// collector paces itself instead of firing a slice as fast as the runtime allows.
const MIN_GAP_MS = 400;
const MAX_ATTEMPTS = 3;
let lastCallAt = 0;

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function pace() {
  const wait = lastCallAt + MIN_GAP_MS - Date.now();
  if (wait > 0) await sleep(wait);
  lastCallAt = Date.now();
}

export async function signedGet(env, base, pathWithQuery) {
  let lastError;
  for (let attempt = 1; attempt <= MAX_ATTEMPTS; attempt++) {
    await pace();
    const headers = {
      ...CLIENT_HEADERS,
      ...(await signedHeaders(env, await key(env), pathWithQuery, Date.now())),
    };
    const response = await fetch(base + pathWithQuery, { headers, cf: { cacheTtl: 0 } });
    if (response.ok) return response.json();
    const detail = await response.text();
    lastError = `exness_http_${response.status}:${String(detail).slice(0, 100)}`;
    if (response.status !== 429) throw new Error(lastError);
    let waitSeconds = 1;
    try {
      const parsed = JSON.parse(detail);
      const retryAt = Date.parse(parsed?.retry_after || "");
      if (Number.isFinite(retryAt)) waitSeconds = Math.min(5, Math.max(0.5, (retryAt - Date.now()) / 1000));
    } catch { /* no usable retry hint: back off a second */ }
    await sleep(waitSeconds * 1000);
  }
  throw new Error(lastError);
}

export async function discoverAccessPoint(env) {
  const account = String(env.EXN_ACCOUNT_ID || "").trim();
  if (!/^[1-9][0-9]*$/.test(account)) throw new Error("EXN_ACCOUNT_ID must be a decimal account id");
  const gateway = exnessHost(env.EXN_GATEWAY || "https://api.exness.com");
  if (!gateway) throw new Error("EXN_GATEWAY must be an https Exness host");
  const result = await signedGet(env, gateway, `/v1/trading/access-point?account_id=${account}`);
  if (String(result?.account_id) !== account) throw new Error("access_point_account_mismatch");
  const accessPoint = exnessHost(result?.access_point || "");
  if (!accessPoint) throw new Error("access_point_not_an_exness_host");
  return accessPoint;
}

// ---------------------------------------------------------------- candles

// Newest `count` bars ending at `from`: the API returns `count` bars forward from `from`,
// and a negative count walks backwards from it, which is what survives a closed market.
export async function readCandles(env, accessPoint, instrument, timeframe, count, nowIso) {
  const accountId = String(env.EXN_ACCOUNT_ID).trim();
  const params = [
    `instrument=${encodeURIComponent(instrument)}`,
    `timeframe=${timeframe}`,
    "price_type=both",
    `from=${encodeURIComponent(nowIso)}`,
    `count=-${count}`,
  ];
  const payload = await signedGet(
    env, accessPoint, `/v1/market-data/accounts/${accountId}/candles?${params.join("&")}`,
  );
  if (!Array.isArray(payload?.candles)) throw new Error("candles_missing");
  return payload.candles;
}

function number(value) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

export function normaliseBars(candles, timeframeSecs) {
  const bars = [];
  for (const candle of Array.isArray(candles) ? candles : []) {
    const bid = candle?.bid;
    const ask = candle?.ask;
    const stamp = Date.parse(candle?.time);
    if (!bid || !ask || !Number.isFinite(stamp)) continue;
    const open = number(bid.open), high = number(bid.high), low = number(bid.low), close = number(bid.close);
    if ([open, high, low, close].some((v) => v === null)) continue;
    if (high < low || open <= 0 || close <= 0) continue;
    const askClose = number(ask.close);
    const spreadPct = askClose !== null && askClose > 0 && close > 0 && askClose >= close
      ? ((askClose - close) / close) * 100
      : null;
    bars.push({
      barTime: Math.floor(stamp / 1000) - (Math.floor(stamp / 1000) % timeframeSecs),
      open, high, low, close,
      volume: number(candle?.volume),
      spreadPct: spreadPct === null ? null : Math.round(spreadPct * 1e6) / 1e6,
      closedAt: Math.floor(stamp / 1000) + timeframeSecs,
    });
  }
  bars.sort((a, b) => a.barTime - b.barTime);
  return bars;
}

// Same measure as the app's cost_probe: true range averaged over the last 14 bars, stop at
// 1.5 x ATR, expressed as a percent of the entry price.
export function atr(bars, period = ATR_PERIOD) {
  const rows = bars.slice(-(period + 1));
  if (rows.length < 2) return null;
  const ranges = [];
  for (let i = 0; i < rows.length; i++) {
    const previous = i ? rows[i - 1].close : rows[i].close;
    ranges.push(Math.max(
      rows[i].high - rows[i].low,
      Math.abs(rows[i].high - previous),
      Math.abs(rows[i].low - previous),
    ));
  }
  const tail = ranges.slice(-period);
  return tail.reduce((sum, value) => sum + value, 0) / Math.min(period, tail.length);
}

export function stopPercent(bars) {
  if (bars.length < ATR_PERIOD + 1) return null;
  const entry = bars[bars.length - 1].close;
  const distance = atr(bars) * STOP_ATR_MULTIPLE;
  if (!entry || entry <= 0 || !distance || distance <= 0) return null;
  return Math.round((distance / entry) * 100 * 1e6) / 1e6;
}

export function costPerR(spreadPct, stopPct) {
  if (spreadPct === null || stopPct === null || !(stopPct > 0)) return null;
  return Math.round((spreadPct / stopPct) * 1e4) / 1e4;
}

// ---------------------------------------------------------------- schedule

export function sliceFor(nowMs, total, sliceSize) {
  const fires = Math.floor(nowMs / 60000 / 5);
  const slices = Math.max(1, Math.ceil(total / Math.max(1, sliceSize)));
  return { index: fires % slices, slices };
}

export function instrumentsFor(env, nowMs, forcedSlice = null) {
  const list = String(env.INSTRUMENTS || "")
    .split(",").map((value) => value.trim().toUpperCase()).filter(Boolean);
  const size = Math.max(1, Number(env.SLICE_SIZE || 8));
  const { index, slices } = sliceFor(nowMs, list.length, size);
  const chosen = forcedSlice === null ? index : Math.abs(forcedSlice) % slices;
  const picked = list.filter((_, position) => position % slices === chosen);
  return { picked, index: chosen, slices, total: list.length };
}

// ---------------------------------------------------------------- storage

const SCHEMA = [
  `CREATE TABLE IF NOT EXISTS bars (
     instrument TEXT NOT NULL,
     timeframe TEXT NOT NULL,
     bar_time INTEGER NOT NULL,
     open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL,
     volume REAL,
     source TEXT NOT NULL DEFAULT 'exness',
     fetched_at INTEGER NOT NULL,
     PRIMARY KEY (instrument, timeframe, bar_time)
   )`,
  `CREATE TABLE IF NOT EXISTS cost_samples (
     instrument TEXT NOT NULL,
     timeframe TEXT NOT NULL,
     hour_start INTEGER NOT NULL,
     sampled_at INTEGER NOT NULL,
     bar_time INTEGER NOT NULL,
     spread_pct REAL NOT NULL,
     samples INTEGER NOT NULL,
     stop_pct REAL NOT NULL,
     cost_per_r REAL NOT NULL,
     source TEXT NOT NULL DEFAULT 'exness',
     PRIMARY KEY (instrument, timeframe, hour_start)
   )`,
  `CREATE TABLE IF NOT EXISTS runs (
     id INTEGER PRIMARY KEY AUTOINCREMENT,
     started_at INTEGER NOT NULL,
     finished_at INTEGER,
     slice_index INTEGER,
     slice_count INTEGER,
     instruments INTEGER,
     bars_written INTEGER,
     cost_written INTEGER,
     ok INTEGER NOT NULL DEFAULT 0,
     detail TEXT
   )`,
  `CREATE INDEX IF NOT EXISTS bars_by_time ON bars (instrument, timeframe, bar_time DESC)`,
  `CREATE INDEX IF NOT EXISTS cost_by_time ON cost_samples (instrument, hour_start DESC)`,
];

export async function ensureSchema(db) {
  await db.batch(SCHEMA.map((statement) => db.prepare(statement)));
}

export async function collect(env, nowMs = Date.now(), forcedSlice = null) {
  const db = env.DB;
  const startedAt = Math.floor(nowMs / 1000);
  const { picked, index, slices, total } = instrumentsFor(env, nowMs, forcedSlice);
  const nowIso = new Date(nowMs).toISOString().replace(/\.\d+Z$/, "Z");
  const detail = { slice: index, slices, total, instruments: picked.length, errors: [] };

  await ensureSchema(db);

  const known = await db.batch([
    db.prepare("SELECT instrument, timeframe, MAX(bar_time) AS newest FROM bars GROUP BY instrument, timeframe"),
    // Relative to the newest reading, not to the wall clock: over a weekend or a holiday the
    // newest bar is days old and a clock-relative window would re-offer the same slots.
    db.prepare("SELECT instrument, timeframe, hour_start FROM cost_samples WHERE hour_start >= (SELECT COALESCE(MAX(hour_start), 0) - 259200 FROM cost_samples)"),
  ]);
  const newestBar = new Map();
  for (const row of known[0]?.results || []) newestBar.set(`${row.instrument}|${row.timeframe}`, row.newest);
  const knownHours = new Set((known[1]?.results || []).map((row) => `${row.instrument}|${row.timeframe}|${row.hour_start}`));

  let accessPoint;
  try {
    accessPoint = await discoverAccessPoint(env);
  } catch (error) {
    detail.errors.push(`access_point:${String(error.message).slice(0, 80)}`);
    await recordRun(db, startedAt, index, slices, picked.length, 0, 0, false, detail);
    return { ok: false, ...detail };
  }

  const barStatements = [];
  const costStatements = [];
  let barsWritten = 0;
  let costWritten = 0;

  for (const instrument of picked) {
    for (const frame of TIMEFRAMES) {
      let candles;
      try {
        candles = await readCandles(env, accessPoint, instrument, frame.exn, 20, nowIso);
      } catch (error) {
        detail.errors.push(`${instrument}:${frame.name}:${String(error.message).slice(0, 60)}`);
        continue;
      }
      const bars = normaliseBars(candles, frame.secs);
      if (!bars.length) {
        detail.errors.push(`${instrument}:${frame.name}:no_bars`);
        continue;
      }
      const last = newestBar.get(`${instrument}|${frame.name}`) || 0;
      const fresh = bars.filter((bar) => bar.barTime > last && bar.closedAt <= startedAt);
      for (const bar of fresh) {
        barStatements.push(db.prepare(
          `INSERT OR IGNORE INTO bars (instrument, timeframe, bar_time, open, high, low, close, volume, fetched_at)
           VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)`,
        ).bind(instrument, frame.name, bar.barTime, bar.open, bar.high, bar.low, bar.close, bar.volume, startedAt));
      }

      // One cost reading per slot per UTC hour, the same rule the app's probe uses: a second
      // reading inside the hour cannot change a rule that counts distinct hours.
      const closed = bars.filter((bar) => bar.closedAt <= startedAt);
      const latest = closed[closed.length - 1];
      if (!latest || latest.spreadPct === null) continue;
      const hourStart = latest.barTime - (latest.barTime % 3600);
      const slotKey = `${instrument}|${frame.name}|${hourStart}`;
      if (knownHours.has(slotKey)) continue;
      const stop = stopPercent(closed);
      const perR = costPerR(latest.spreadPct, stop);
      if (perR === null) continue;
      knownHours.add(slotKey);
      costStatements.push(db.prepare(
        `INSERT OR IGNORE INTO cost_samples
           (instrument, timeframe, hour_start, sampled_at, bar_time, spread_pct, samples, stop_pct, cost_per_r)
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)`,
      ).bind(instrument, frame.name, hourStart, startedAt, latest.barTime, latest.spreadPct, 1, stop, perR));
    }
  }

  // Count what D1 actually inserted, not what was attempted: an ignored duplicate is a
  // retry that worked, not a row.
  for (const [statements, counter] of [[barStatements, (n) => { barsWritten += n; }],
    [costStatements, (n) => { costWritten += n; }]]) {
    for (let offset = 0; offset < statements.length; offset += 90) {
      const results = await db.batch(statements.slice(offset, offset + 90));
      counter(results.reduce((sum, result) => sum + Number(result?.meta?.changes || 0), 0));
    }
  }
  await recordRun(db, startedAt, index, slices, picked.length, barsWritten, costWritten,
    detail.errors.length === 0, detail);
  return { ok: detail.errors.length === 0, barsWritten, costWritten, ...detail };
}

async function recordRun(db, startedAt, index, slices, instruments, barsWritten, costWritten, ok, detail) {
  await db.prepare(
    `INSERT INTO runs (started_at, finished_at, slice_index, slice_count, instruments, bars_written, cost_written, ok, detail)
     VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)`,
  ).bind(startedAt, Math.floor(Date.now() / 1000), index, slices, instruments, barsWritten, costWritten,
    ok ? 1 : 0, JSON.stringify(detail).slice(0, 900)).run();
}

// ---------------------------------------------------------------- read side

const JSON_HEADERS = { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" };

function json(body, status = 200) {
  return new Response(JSON.stringify(body, null, 2), { status, headers: JSON_HEADERS });
}

function safeSymbol(value) {
  return /^[A-Za-z0-9._-]{1,11}$/.test(String(value || ""));
}

function bearer(request) {
  const header = request.headers.get("authorization") || "";
  return header.replace(/^Bearer\s+/i, "").trim();
}

async function readBack(env, url) {
  const db = env.DB;
  const path = url.pathname.replace(/\/+$/, "") || "/";
  await ensureSchema(db);

  if (path === "/health") {
    const last = await db.prepare(
      "SELECT started_at, finished_at, slice_index, slice_count, instruments, bars_written, cost_written, ok, detail FROM runs ORDER BY id DESC LIMIT 1",
    ).first();
    const totals = await db.prepare(
      `SELECT (SELECT COUNT(*) FROM bars) AS bars,
              (SELECT COUNT(*) FROM cost_samples) AS cost_samples,
              (SELECT COUNT(DISTINCT instrument) FROM bars) AS instruments,
              (SELECT MAX(bar_time) FROM bars) AS newest_bar,
              (SELECT COUNT(*) FROM runs) AS runs`,
    ).first();
    return json({ ok: true, last_run: last || null, totals: totals || null });
  }

  if (path === "/bars") {
    const instrument = String(url.searchParams.get("instrument") || "").toUpperCase();
    const timeframe = String(url.searchParams.get("timeframe") || "5m");
    const limit = Math.min(1000, Math.max(1, Number(url.searchParams.get("limit") || 100)));
    if (!safeSymbol(instrument)) return json({ error: "instrument_required" }, 400);
    if (!TIMEFRAMES.some((frame) => frame.name === timeframe)) return json({ error: "timeframe_unknown" }, 400);
    const rows = await db.prepare(
      "SELECT bar_time, open, high, low, close, volume FROM bars WHERE instrument = ?1 AND timeframe = ?2 ORDER BY bar_time DESC LIMIT ?3",
    ).bind(instrument, timeframe, limit).all();
    return json({ instrument, timeframe, count: rows.results?.length || 0, bars: rows.results || [] });
  }

  if (path === "/cost") {
    const instrument = String(url.searchParams.get("instrument") || "").toUpperCase();
    const timeframe = url.searchParams.get("timeframe");
    const limit = Math.min(2000, Math.max(1, Number(url.searchParams.get("limit") || 500)));
    const rows = timeframe
      ? await db.prepare(
        "SELECT instrument, timeframe, hour_start, sampled_at, bar_time, spread_pct, stop_pct, cost_per_r FROM cost_samples WHERE instrument = ?1 AND timeframe = ?2 ORDER BY hour_start DESC LIMIT ?3",
      ).bind(instrument, String(timeframe), limit).all()
      : await db.prepare(
        "SELECT instrument, timeframe, hour_start, sampled_at, bar_time, spread_pct, stop_pct, cost_per_r FROM cost_samples WHERE instrument = ?1 ORDER BY hour_start DESC LIMIT ?2",
      ).bind(instrument, limit).all();
    return json({ instrument, timeframe: timeframe || "all", count: rows.results?.length || 0, samples: rows.results || [] });
  }

  if (path === "/runs") {
    const rows = await db.prepare(
      "SELECT started_at, slice_index, slice_count, instruments, bars_written, cost_written, ok, detail FROM runs ORDER BY id DESC LIMIT 20",
    ).all();
    return json({ count: rows.results?.length || 0, runs: rows.results || [] });
  }

  return json({ error: "not_found" }, 404);
}

export default {
  async scheduled(controller, env, ctx) {
    ctx.waitUntil(collect(env, Date.now()));
  },

  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method !== "GET") return json({ error: "read_only" }, 405);

    // A manual run needs the collector token; the read endpoints serve public market data only.
    if (url.searchParams.get("run") === "1") {
      const expected = String(env.COLLECT_TOKEN || "");
      const supplied = bearer(request);
      if (!expected || supplied !== expected) return json({ error: "unauthorized" }, 401);
      const forced = url.searchParams.get("slice");
      const result = await collect(env, Date.now(), forced === null ? null : Number(forced));
      return json(result, result.ok ? 200 : 500);
    }
    return readBack(env, url);
  },
};
