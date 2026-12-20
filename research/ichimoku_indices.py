"""The pre-registered Ichimoku test on indices and gold, daily.

Rule, universe, costs and pass bar are in `docs/ICHIMOKU_INDICES_PREREGISTRATION.md`, committed
before this ran. Tenkan 9, Kijun 26, Senkou B 52 and Chikou 26 are the standard parameters and
none of them is searched.

Usage:
  python3 research/ichimoku_indices.py --data /tmp/tsl --out /tmp/tsl/ichimoku_indices.json
"""
import argparse
import json
import math
import os
import statistics
import sys
import urllib.request
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "backend"))

import slow_trend_daily as trend  # noqa: E402
from deflated_sharpe import deflated_sharpe  # noqa: E402

SYMBOLS = {"SPX": "^GSPC", "NDX": "^NDX", "DAX": "^GDAXI", "NIKKEI": "^N225",
           "FTSE": "^FTSE", "HANGSENG": "^HSI", "STOXX50": "^STOXX50E", "XAUUSD": "GC=F"}
TENKAN, KIJUN, SENKOU_B, CHIKOU = 9, 26, 52, 26
SPLIT = "2016-01-01"
TRIALS = 985
FX_SPREAD_PROXY = 0.00013  # the median measured FX spread; no index spread has been measured


def fetch(symbol, data_dir, name):
    path = os.path.join(data_dir, f"idx_{name}_1d.csv")
    if os.path.exists(path):
        return path
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           f"?interval=1d&range=15y&includePrePost=false")
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    payload = json.loads(urllib.request.urlopen(request, timeout=60).read())
    result = payload["chart"]["result"][0]
    quote = result["indicators"]["quote"][0]
    rows = []
    for index, stamp in enumerate(result["timestamp"]):
        values = [quote[key][index] for key in ("open", "high", "low", "close")]
        if any(value is None for value in values):
            continue
        rows.append((int(stamp), *(float(value) for value in values)))
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write("%d,%.6f,%.6f,%.6f,%.6f\n" % row)
    return path


def midpoint(bars, index, window):
    if index + 1 < window:
        return None
    chunk = bars[index - window + 1:index + 1]
    return (max(bar[2] for bar in chunk) + min(bar[3] for bar in chunk)) / 2.0


def state_at(bars, index, previous):
    """+1 long, -1 short, 0 flat, from the standard Ichimoku conditions."""
    if index < SENKOU_B + KIJUN + 1:
        return 0
    close = bars[index][4]
    tenkan = midpoint(bars, index, TENKAN)
    kijun = midpoint(bars, index, KIJUN)
    cloud_a = midpoint(bars, index - KIJUN, TENKAN + KIJUN) if False else None
    # Senkou A is the midpoint of the two lines 26 bars back, projected forward.
    tenkan_then = midpoint(bars, index - KIJUN, TENKAN)
    kijun_then = midpoint(bars, index - KIJUN, KIJUN)
    senkou_a = (tenkan_then + kijun_then) / 2.0
    senkou_b = midpoint(bars, index - KIJUN, SENKOU_B)
    if None in (tenkan, kijun, senkou_a, senkou_b):
        return previous
    cloud_top, cloud_bottom = max(senkou_a, senkou_b), min(senkou_a, senkou_b)
    chikou_above = close > bars[index - CHIKOU][4]
    state = previous
    if close > cloud_top and tenkan > kijun and chikou_above:
        state = 1
    elif close < cloud_bottom and tenkan < kijun and not chikou_above:
        state = -1
    elif state == 1 and (tenkan < kijun or close < cloud_top):
        state = 0
    elif state == -1 and (tenkan > kijun or close > cloud_bottom):
        state = 0
    return state


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default="/tmp/tsl")
    parser.add_argument("--out", default="/tmp/tsl/ichimoku_indices.json")
    args = parser.parse_args()

    series, index_of, stamps, excluded = {}, {}, {}, {}
    for name, symbol in SYMBOLS.items():
        try:
            path = fetch(symbol, args.data, name)
        except Exception as exc:  # noqa: BLE001 - one symbol failing must not stop the rest
            excluded[name] = f"fetch failed: {type(exc).__name__}"
            continue
        rows = []
        with open(path) as handle:
            for line in handle:
                parts = line.strip().split(",")
                if len(parts) == 5:
                    rows.append((int(parts[0]), float(parts[1]), float(parts[2]),
                                 float(parts[3]), float(parts[4])))
        if len(rows) < 400:
            excluded[name] = f"only {len(rows)} bars"
            continue
        series[name] = rows
        index_of[name] = {stamp: index for index, (stamp, *_) in enumerate(rows)}
        stamps[name] = [stamp for stamp, *_ in rows]
    dates = sorted({stamp for name in series for stamp in index_of[name]})
    rebalances = trend.weekly_grid(dates)
    split = int(datetime(2016, 1, 1, tzinfo=timezone.utc).timestamp())
    spreads = {name: {"spread_pct": FX_SPREAD_PROXY, "source": "fx_proxy"} for name in series}

    states, previous_weights, periods = {}, {}, []
    for position, day in enumerate(rebalances):
        weights = {}
        raw = {}
        for name, rows in series.items():
            index = trend.last_index_at_or_before(stamps[name], day)
            if index is None:
                continue
            direction = state_at(rows, index, states.get(name, 0))
            states[name] = direction
            vol = trend.volatility([row[4] for row in rows], index)
            if not direction or not vol:
                continue
            raw[name] = direction * (1.0 / vol)
        if raw:
            gross = sum(abs(value) for value in raw.values())
            weights = {name: value / gross for name, value in raw.items()}
            cap = trend.POSITION_CAP_MULTIPLE / max(len(weights), 1)
            weights = {name: math.copysign(min(abs(value), cap), value)
                       for name, value in weights.items()}
            gross = sum(abs(value) for value in weights.values())
            weights = {name: value / gross for name, value in weights.items()}
        end = rebalances[position + 1] if position + 1 < len(rebalances) else dates[-1]
        cost = sum(abs(weights.get(name, 0.0) - previous_weights.get(name, 0.0))
                   * spreads[name]["spread_pct"] / 100.0
                   for name in set(weights) | set(previous_weights))
        gross_return = 0.0
        for name, weight in weights.items():
            closes = [row[4] for row in series[name]]
            start = trend.last_index_at_or_before(stamps[name], day)
            stop = max(start, len([1 for stamp in stamps[name] if stamp <= end]) - 1)
            for index in range(start + 1, stop + 1):
                gross_return += weight * (closes[index] / closes[index - 1] - 1.0)
        periods.append({"start": day, "end": end, "gross": gross_return, "cost": cost,
                        "net": gross_return - cost})
        previous_weights = weights

    out = [period for period in periods if period["start"] >= split]
    insample = [period for period in periods if period["start"] < split]
    middle = out[len(out) // 2]["start"]
    result = {
        "rule": {"tenkan": TENKAN, "kijun": KIJUN, "senkou_b": SENKOU_B, "chikou": CHIKOU,
                 "trials": TRIALS, "spread_proxy_pct": FX_SPREAD_PROXY},
        "excluded": excluded, "instruments": sorted(series),
        "all": trend.stats(periods), "in_sample": trend.stats(insample),
        "out_of_sample": trend.stats(out),
        "oos_first_half": trend.stats([p for p in out if p["start"] < middle]),
        "oos_second_half": trend.stats([p for p in out if p["start"] >= middle]),
    }
    oos = result["out_of_sample"]
    if oos.get("weeks"):
        result["deflated"] = deflated_sharpe(
            oos["mean_net_weekly_pct"] / 100.0 / (oos["annualised_vol_pct"] / 100.0
                                                  / math.sqrt(52)),
            oos["weeks"], trials=TRIALS, trial_sr_variance=1.0)
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, sort_keys=True, default=str)
    print(json.dumps({k: result[k] for k in ("instruments", "excluded", "out_of_sample",
                                             "oos_first_half", "oos_second_half")},
                     indent=2, default=str)[:3000])


if __name__ == "__main__":
    main()
