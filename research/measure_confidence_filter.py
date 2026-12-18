"""Does a bars-only expected-move filter block the losers or just block trades?

The forecast layer is at chance on direction, so the confidence filter cannot lean on it. This
estimates the move the price is likely to make over the holding horizon from the bars alone -
recent realised volatility, scaled by the square root of the horizon - and refuses a trade when
that estimate does not cover what the trade costs.

The question this answers is not "does it reduce loss" (any filter that refuses trades reduces
loss) but "are the trades it refuses the losers". A filter that blocks good trades as often as
bad ones has no information in it and should go.

Usage:
    python3 research/measure_confidence_filter.py [--bench /app/data/bench/deep] [--multiple 2.5]
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
from pathlib import Path

HORIZON_BARS = 24      # the holding cap the trades are simulated with
LOOKBACK = 20          # bars of returns behind the volatility estimate
TARGET_MULTIPLE = 2.0
STOP_ATR_MULTIPLE = 1.5
ATR_PERIOD = 14


def load_bars(path: Path) -> list[dict]:
    rows = []
    with path.open(newline="") as sink:
        for row in csv.DictReader(sink):
            rows.append({"ts": int(row["timestamp"]), "open": float(row["open"]),
                         "high": float(row["high"]), "low": float(row["low"]),
                         "close": float(row["close"]), "spread": float(row["spread"] or 0)})
    return rows


def atr(bars: list[dict], index: int, period: int = ATR_PERIOD) -> float:
    trs = []
    for j in range(max(1, index - period + 1), index + 1):
        prev = bars[j - 1]["close"]
        trs.append(max(bars[j]["high"] - bars[j]["low"],
                       abs(bars[j]["high"] - prev), abs(bars[j]["low"] - prev)))
    return sum(trs) / len(trs) if trs else 0.0


def realised_vol(bars: list[dict], index: int, lookback: int = LOOKBACK) -> float | None:
    """Standard deviation of the last [lookback] log returns, ending at [index]."""
    if index - lookback < 1:
        return None
    rets = []
    for j in range(index - lookback + 1, index + 1):
        if bars[j - 1]["close"] <= 0 or bars[j]["close"] <= 0:
            return None
        rets.append(math.log(bars[j]["close"] / bars[j - 1]["close"]))
    if len(rets) < 5:
        return None
    return statistics.pstdev(rets)


def simulate(bars: list[dict], index: int, direction: int) -> dict | None:
    """One trade under the current exit rules: 1.5 ATR stop, 2R target, 24-bar cap."""
    if index + 2 >= len(bars):
        return None
    a = atr(bars, index)
    if a <= 0:
        return None
    entry = bars[index + 1]["open"]
    stop_distance = STOP_ATR_MULTIPLE * a
    stop = entry - direction * stop_distance
    target = entry + direction * TARGET_MULTIPLE * stop_distance
    for j in range(index + 1, min(len(bars), index + 1 + HORIZON_BARS)):
        if direction > 0:
            if bars[j]["low"] <= stop:
                return {"r": -1.0, "stop_distance": stop_distance, "entry": entry}
            if bars[j]["high"] >= target:
                return {"r": TARGET_MULTIPLE, "stop_distance": stop_distance, "entry": entry}
        else:
            if bars[j]["high"] >= stop:
                return {"r": -1.0, "stop_distance": stop_distance, "entry": entry}
            if bars[j]["low"] <= target:
                return {"r": TARGET_MULTIPLE, "stop_distance": stop_distance, "entry": entry}
    last = bars[min(len(bars) - 1, index + HORIZON_BARS)]["close"]
    return {"r": (last - entry) / stop_distance * direction,
            "stop_distance": stop_distance, "entry": entry}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--bench", default="/app/data/bench/deep")
    parser.add_argument("--multiple", type=float, default=2.5)
    parser.add_argument("--horizon", type=int, default=HORIZON_BARS)
    parser.add_argument("--sweep", action="store_true",
                        help="report a grid of horizons and multiples instead of one setting")
    args = parser.parse_args()

    if args.sweep:
        return sweep(args)

    bench = Path(args.bench)
    series_dir = bench / "series"
    panel_path = bench / "table" / "panel.csv"
    if not series_dir.is_dir() or not panel_path.exists():
        raise SystemExit(f"bench not found at {bench}")

    # Direction comes from the same ensemble median the panel carries, so the filter is measured
    # on the trades the system would actually have taken rather than on a synthetic signal.
    origins: dict[str, dict[int, float]] = {}
    engine_cols = None
    with panel_path.open(newline="") as sink:
        reader = csv.DictReader(sink)
        engine_cols = [c for c in reader.fieldnames or [] if c.endswith("_forecast")]
        for row in reader:
            if row.get("has_outcome") != "1":
                continue
            values = [float(row[c]) for c in engine_cols if row.get(c)]
            if not values:
                continue
            # The panel names the series with its frame ("EURUSD_4h"); the file is <symbol>_4h.csv.
            symbol = str(row["series"]).split("_")[0]
            origins.setdefault(symbol, {})[int(row["origin_ts"])] = statistics.median(values)

    pooled = {"blocked": [], "allowed": []}
    per_series = {}
    for series, forecasts in sorted(origins.items()):
        bars_path = series_dir / f"{series}_4h.csv"
        if not bars_path.exists():
            continue
        bars = load_bars(bars_path)
        index_of = {b["ts"]: i for i, b in enumerate(bars)}
        blocked, allowed = [], []
        for ts, forecast in sorted(forecasts.items()):
            i = index_of.get(ts)
            if i is None:
                continue
            sigma = realised_vol(bars, i)
            if sigma is None:
                continue
            direction = 1 if forecast > bars[i]["close"] else -1
            trade = simulate(bars, i, direction)
            if trade is None:
                continue
            expected_move = sigma * bars[i]["close"] * math.sqrt(args.horizon)
            cost = bars[i]["spread"]
            net_r = trade["r"] - (cost / trade["stop_distance"] if trade["stop_distance"] else 0.0)
            record = {"r": trade["r"], "net_r": net_r, "cost": cost,
                      "expected_move": expected_move, "cost_r": cost / trade["stop_distance"]
                      if trade["stop_distance"] else None}
            if cost > 0 and expected_move < args.multiple * cost:
                blocked.append(record)
            else:
                allowed.append(record)
        per_series[series] = _summary(blocked, allowed)
        pooled["blocked"].extend(blocked)
        pooled["allowed"].extend(allowed)

    report = {"bench": str(bench), "multiple": args.multiple, "horizon_bars": args.horizon,
              "lookback_bars": LOOKBACK, "per_series": per_series,
              "pooled": _summary(pooled["blocked"], pooled["allowed"]),
              "note": ("Direction comes from the ensemble median in the panel. Blocked means the "
                       "bars-only expected move was below the multiple of the measured spread. "
                       "net_r subtracts the spread once, as a round trip.")}
    print(json.dumps(report, indent=1))
    return 0


def _load(bench: Path):
    """Every simulated trade once, so a grid does not re-simulate the same origins."""
    series_dir = bench / "series"
    panel_path = bench / "table" / "panel.csv"
    engine_cols = None
    origins: dict[str, dict[int, float]] = {}
    with panel_path.open(newline="") as sink:
        reader = csv.DictReader(sink)
        engine_cols = [c for c in reader.fieldnames or [] if c.endswith("_forecast")]
        for row in reader:
            if row.get("has_outcome") != "1":
                continue
            values = [float(row[c]) for c in engine_cols if row.get(c)]
            if not values:
                continue
            symbol = str(row["series"]).split("_")[0]
            origins.setdefault(symbol, {})[int(row["origin_ts"])] = statistics.median(values)
    trades = []
    for symbol, forecasts in sorted(origins.items()):
        bars_path = series_dir / f"{symbol}_4h.csv"
        if not bars_path.exists():
            continue
        bars = load_bars(bars_path)
        index_of = {b["ts"]: i for i, b in enumerate(bars)}
        for ts, forecast in sorted(forecasts.items()):
            i = index_of.get(ts)
            if i is None:
                continue
            sigma = realised_vol(bars, i)
            if sigma is None:
                continue
            direction = 1 if forecast > bars[i]["close"] else -1
            trade = simulate(bars, i, direction)
            if trade is None:
                continue
            trades.append({"symbol": symbol, "sigma": sigma, "price": bars[i]["close"],
                           "cost": bars[i]["spread"], "r": trade["r"],
                           "stop_distance": trade["stop_distance"]})
    return trades


def sweep(args) -> int:
    """Where does the filter start to bite, and are the trades it refuses the losers?"""
    bench = Path(args.bench)
    trades = _load(bench)
    rows = []
    for horizon in (1, 2, 4, 6, 12, 24):
        for multiple in (2.5, 5.0, 10.0):
            blocked, allowed = [], []
            for t in trades:
                if t["cost"] <= 0 or t["stop_distance"] <= 0:
                    continue
                expected = t["sigma"] * t["price"] * math.sqrt(horizon)
                net_r = t["r"] - t["cost"] / t["stop_distance"]
                (blocked if expected < multiple * t["cost"] else allowed).append(net_r)
            total = len(blocked) + len(allowed)
            rows.append({
                "horizon_bars": horizon, "multiple": multiple,
                "trades": total, "blocked": len(blocked),
                "blocked_share_pct": round(100 * len(blocked) / total, 2) if total else 0.0,
                "blocked_mean_net_r": round(statistics.mean(blocked), 4) if blocked else None,
                "allowed_mean_net_r": round(statistics.mean(allowed), 4) if allowed else None,
                "net_r_removed": round(sum(blocked), 1) if blocked else 0.0,
                "net_r_kept": round(sum(allowed), 1) if allowed else 0.0,
            })
    print(json.dumps({"bench": str(bench), "trades": len(trades), "grid": rows,
                      "note": ("A filter earns its place when blocked_mean_net_r is worse than "
                               "allowed_mean_net_r by enough to matter, at a blocked share that "
                               "still leaves trades to take.")}, indent=1))
    return 0


def _summary(blocked: list[dict], allowed: list[dict]) -> dict:
    def stats(rows: list[dict]) -> dict:
        if not rows:
            return {"n": 0}
        rs = [r["r"] for r in rows]
        nets = [r["net_r"] for r in rows]
        return {"n": len(rows), "mean_r": round(statistics.mean(rs), 4),
                "mean_net_r": round(statistics.mean(nets), 4),
                "sum_net_r": round(sum(nets), 2),
                "wins": sum(1 for x in rs if x > 0),
                "win_rate": round(100 * sum(1 for x in rs if x > 0) / len(rs), 1)}
    b, a = stats(blocked), stats(allowed)
    total = (b.get("n", 0) + a.get("n", 0)) or 1
    return {"blocked": b, "allowed": a,
            "blocked_share": round(100 * b.get("n", 0) / total, 1),
            "net_r_removed": round(b.get("sum_net_r", 0.0), 2),
            "net_r_kept": round(a.get("sum_net_r", 0.0), 2)}


if __name__ == "__main__":
    raise SystemExit(main())
