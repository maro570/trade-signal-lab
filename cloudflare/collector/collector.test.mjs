import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const source = readFileSync(new URL("./worker.js", import.meta.url), "utf8");
const mod = await import("data:text/javascript;base64," + Buffer.from(source).toString("base64"));

const {
  base64url, hexToBytes, normaliseBars, atr, stopPercent, costPerR,
  sliceFor, instrumentsFor, signedPayload, importPrivateKey,
} = mod;

function candle(time, bidClose, askClose, spread = 0.0002) {
  return {
    time,
    volume: 10,
    bid: { open: bidClose, high: bidClose + 0.0005, low: bidClose - 0.0005, close: bidClose },
    ask: {
      open: bidClose + spread, high: bidClose + 0.0005 + spread,
      low: bidClose - 0.0005 + spread, close: askClose,
    },
  };
}

test("bars carry the bid side and the quoted spread of the same bar", () => {
  const bars = normaliseBars([candle("2026-12-18T20:20:00+00:00", 1.1, 1.1002)], 300);
  assert.equal(bars.length, 1);
  assert.equal(bars[0].barTime, Date.parse("2026-12-18T20:20:00Z") / 1000);
  assert.equal(bars[0].close, 1.1);
  assert.ok(Math.abs(bars[0].spreadPct - 0.0181818) < 1e-6);
  assert.equal(bars[0].closedAt, bars[0].barTime + 300);
});

test("a bar whose ask is missing or below the bid is not given a made-up spread", () => {
  const bars = normaliseBars([
    { time: "2026-12-18T20:20:00+00:00", bid: { open: 1, high: 1, low: 1, close: 1 } },
    { time: "2026-12-18T20:25:00+00:00", bid: { open: 1, high: 1, low: 1, close: 1 }, ask: { open: 1, high: 1, low: 1, close: 0.9 } },
  ], 300);
  assert.equal(bars.length, 1);
  assert.equal(bars[0].spreadPct, null);
});

test("bar times snap to the frame, so the same bar cannot land twice", () => {
  const bars = normaliseBars([
    candle("2026-12-18T20:21:00+00:00", 1.1, 1.1002),
    candle("2026-12-18T20:24:59+00:00", 1.1, 1.1002),
  ], 300);
  assert.equal(new Set(bars.map((bar) => bar.barTime)).size, 1);
});

test("ATR matches the app's average of the last 14 true ranges", () => {
  const bars = Array.from({ length: 20 }, (_, i) => ({
    barTime: i * 300, open: 1, high: 1.001, low: 0.999, close: 1, closedAt: i * 300 + 300,
  }));
  assert.ok(Math.abs(atr(bars) - 0.002) < 1e-12);
  assert.equal(atr(bars.slice(0, 1)), null);
});

test("stop percent is 1.5 x ATR over the entry price", () => {
  const bars = Array.from({ length: 20 }, (_, i) => ({
    barTime: i * 300, open: 1, high: 1.001, low: 0.999, close: 1, closedAt: i * 300 + 300,
  }));
  assert.ok(Math.abs(stopPercent(bars) - 0.3) < 1e-9);
  assert.equal(stopPercent(bars.slice(0, 10)), null);
});

test("cost per R needs a real spread and a real stop", () => {
  assert.equal(costPerR(0.01, 0.3), 0.0333);
  assert.equal(costPerR(null, 0.3), null);
  assert.equal(costPerR(0.01, 0), null);
});

test("the slice walks the whole list before repeating", () => {
  const total = 43, size = 8;
  const first = sliceFor(0, total, size);
  assert.equal(first.slices, 6);
  const seen = new Set();
  for (let fire = 0; fire < first.slices; fire++) {
    const picked = instrumentsFor(
      { INSTRUMENTS: Array.from({ length: total }, (_, i) => `S${i}`).join(","), SLICE_SIZE: String(size) },
      fire * 5 * 60000,
    );
    picked.picked.forEach((symbol) => seen.add(symbol));
  }
  assert.equal(seen.size, total);
});

test("the signed payload keeps the field order and has no spaces", () => {
  const payload = signedPayload("key", "/v1/x?a=1", 1700000000000);
  assert.equal(
    payload,
    '{"api_key":"key","idempotency_key":"","timestamp":1700000000000,"sign_version":1,"method":"GET","path":"/v1/x?a=1","body_hash":""}',
  );
});

test("an Exness key that is not 128 hex characters is refused", async () => {
  await assert.rejects(() => importPrivateKey("not-a-key"));
  const key = await importPrivateKey("11".repeat(64));
  assert.equal(key.type, "private");
  assert.equal(key.algorithm.name, "Ed25519");
});

test("base64url and hex helpers agree with the wire format", () => {
  assert.equal(base64url(new Uint8Array([0xfb, 0xff])), "-_8");
  assert.deepEqual([...hexToBytes("00ff")], [0, 255]);
});
