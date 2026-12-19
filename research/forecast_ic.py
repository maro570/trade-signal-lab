"""Does the forecast carry any information, and at which horizon?

Everything else in this project measures what happens around a signal: cost, fills,
drawdown, gates. None of it answers the first question. The information coefficient does:
it is the rank correlation between the forecast and the return that followed it, and if it
is zero then every other number is a description of noise being traded.

Rank correlation, not linear: a forecast that is right about order and wrong about scale is
still informative, and a linear coefficient would punish the scale. Per instrument and per
horizon, because a forecast can be informative at three days and worthless at one hour, and
pooling the two hides exactly the difference this project needs.

Every row is reported with its sample size and a Fisher-z confidence interval. A correlation
of 0.06 on 40 observations is not a finding and the interval says so; the sample needed to
place a 0.10 correlation inside a ±0.10 interval is about 384 observations, which is the bar
this path should be read against.

Two sources. The live store is the engine's own forecast journal
(`forecast_monitor.forecast_observations`): each row already carries the origin close, the
forecast close and, once resolved, the actual close. A JSONL file of the same fields is
accepted for a run against an exported snapshot. Nothing here is computed from a
reconstructed or remembered forecast - a missing store is an error, not an empty result.

Usage:
  python3 research/forecast_ic.py --store /app/data/forecast_monitor.sqlite3 --out /tmp/ic.json
  python3 research/forecast_ic.py --jsonl /tmp/forecasts.jsonl
"""
import argparse
import json
import math
import sqlite3
import sys

MIN_SAMPLES_FOR_CI = 4


def _ranks(values):
    """Average ranks, so ties do not depend on the order they arrived in."""
    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    position = 0
    while position < len(order):
        end = position
        while end + 1 < len(order) and values[order[end + 1]] == values[order[position]]:
            end += 1
        average = (position + end) / 2.0 + 1.0
        for index in range(position, end + 1):
            ranks[order[index]] = average
        position = end + 1
    return ranks


def spearman(xs, ys):
    """Rank correlation, None when it cannot be computed.

    A constant series has no rank variation, so the correlation is undefined rather than
    zero: zero would claim evidence of no information where there is no evidence at all.
    """
    if len(xs) != len(ys) or len(xs) < 3:
        return None
    rank_x, rank_y = _ranks(list(xs)), _ranks(list(ys))
    if len(set(rank_x)) < 2 or len(set(rank_y)) < 2:
        return None
    mean_x = sum(rank_x) / len(rank_x)
    mean_y = sum(rank_y) / len(rank_y)
    covariance = sum((x - mean_x) * (y - mean_y) for x, y in zip(rank_x, rank_y))
    variance_x = sum((x - mean_x) ** 2 for x in rank_x)
    variance_y = sum((y - mean_y) ** 2 for y in rank_y)
    if variance_x <= 0 or variance_y <= 0:
        return None
    return covariance / math.sqrt(variance_x * variance_y)


def fisher_interval(r, n, z=1.96):
    """The 95% interval for a correlation, by Fisher's z transform."""
    if r is None or n is None or n < MIN_SAMPLES_FOR_CI or abs(r) >= 1.0:
        return None, None
    transformed = math.atanh(r)
    half_width = z / math.sqrt(n - 3)
    return math.tanh(transformed - half_width), math.tanh(transformed + half_width)


def samples_for_half_width(half_width, z=1.96):
    """How many observations place a correlation inside ±`half_width`."""
    if half_width <= 0:
        raise ValueError("half_width_must_be_positive")
    return int(math.ceil((z / half_width) ** 2)) + 3


def hit_rate(pairs):
    """Share of forecasts whose sign matched the realised return's sign."""
    decided = [(f, a) for f, a in pairs if f != 0 and a != 0]
    if not decided:
        return None
    return sum(1 for forecast, actual in decided if (forecast > 0) == (actual > 0)) / len(decided)


def information_coefficient(pairs, minimum_samples=1):
    """IC for one instrument-horizon cell: rank correlation, n, interval and hit rate."""
    cleaned = [(float(f), float(a)) for f, a in pairs
               if isinstance(f, (int, float)) and isinstance(a, (int, float))
               and math.isfinite(f) and math.isfinite(a)]
    n = len(cleaned)
    if n < minimum_samples:
        return {"n": n, "ic": None, "ci_low": None, "ci_high": None, "hit_rate": None,
                "status": "insufficient_samples"}
    r = spearman([f for f, _a in cleaned], [a for _f, a in cleaned])
    low, high = fisher_interval(r, n)
    return {
        "n": n,
        "ic": round(r, 5) if r is not None else None,
        "ci_low": round(low, 5) if low is not None else None,
        "ci_high": round(high, 5) if high is not None else None,
        "hit_rate": round(hit_rate(cleaned), 4) if hit_rate(cleaned) is not None else None,
        "status": "measured" if r is not None else "degenerate_series",
    }


def group_by_cell(rows):
    """Group (symbol, timeframe, horizon, forecast_return, realised_return) rows into cells."""
    cells = {}
    for row in rows:
        key = (str(row["symbol"]).upper(), str(row["timeframe"]), int(row["horizon_candles"]))
        cells.setdefault(key, []).append((row["forecast_return"], row["realised_return"]))
    return cells


def report(rows, minimum_samples=30):
    """The IC table, with a pooled row per horizon beside the per-instrument cells."""
    cells = group_by_cell(rows)
    table = []
    for (symbol, timeframe, horizon), pairs in sorted(cells.items()):
        cell = information_coefficient(pairs, minimum_samples=minimum_samples)
        table.append({"symbol": symbol, "timeframe": timeframe, "horizon_candles": horizon, **cell})
    pooled = {}
    for (symbol, timeframe, horizon), pairs in cells.items():
        pooled.setdefault(horizon, []).extend(pairs)
    pooled_rows = {str(horizon): information_coefficient(pairs, minimum_samples=minimum_samples)
                   for horizon, pairs in sorted(pooled.items())}
    measured = [row for row in table if row["status"] == "measured"]
    return {
        "cells": table,
        "pooled_by_horizon": pooled_rows,
        "measured_cells": len(measured),
        "cells_with_positive_ic": sum(1 for row in measured if (row["ic"] or 0) > 0),
        "cells_whose_interval_excludes_zero": sum(
            1 for row in measured
            if row["ci_low"] is not None and (row["ci_low"] > 0 or row["ci_high"] < 0)),
        "sample_for_010_ic": samples_for_half_width(0.10),
        "minimum_samples_per_cell": minimum_samples,
    }


def rows_from_store(path, *, model=None, record_kind=None):
    """Resolved forecast observations, as forecast return and realised return."""
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    connection.row_factory = sqlite3.Row
    try:
        query = ("SELECT symbol, timeframe, horizon_candles, origin_close, forecast_close, "
                 "actual_close, model, record_kind FROM forecast_observations "
                 "WHERE actual_close IS NOT NULL")
        parameters = []
        if model:
            query += " AND model = ?"
            parameters.append(model)
        if record_kind:
            query += " AND record_kind = ?"
            parameters.append(record_kind)
        rows = connection.execute(query, parameters).fetchall()
    finally:
        connection.close()
    out = []
    for row in rows:
        origin = float(row["origin_close"])
        if origin <= 0:
            continue
        out.append({"symbol": row["symbol"], "timeframe": row["timeframe"],
                    "horizon_candles": int(row["horizon_candles"]),
                    "forecast_return": float(row["forecast_close"]) / origin - 1.0,
                    "realised_return": float(row["actual_close"]) / origin - 1.0,
                    "model": row["model"]})
    return out


def rows_from_jsonl(path):
    out = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            if row.get("actual_close") is None or row.get("origin_close") is None:
                continue
            origin = float(row["origin_close"])
            if origin <= 0:
                continue
            out.append({"symbol": row["symbol"], "timeframe": row["timeframe"],
                        "horizon_candles": int(row["horizon_candles"]),
                        "forecast_return": float(row["forecast_close"]) / origin - 1.0,
                        "realised_return": float(row["actual_close"]) / origin - 1.0,
                        "model": row.get("model", "")})
    return out


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--store", default="")
    parser.add_argument("--jsonl", default="")
    parser.add_argument("--model", default="")
    parser.add_argument("--record-kind", default="")
    parser.add_argument("--minimum-samples", type=int, default=30)
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv[1:])
    if not args.store and not args.jsonl:
        print("no forecast source: pass --store or --jsonl. An empty result here would say "
              "the forecast has no information when nothing was measured.", file=sys.stderr)
        return 2
    rows = (rows_from_store(args.store, model=args.model or None,
                            record_kind=args.record_kind or None)
            if args.store else rows_from_jsonl(args.jsonl))
    if not rows:
        print("the source holds no resolved forecast observations; nothing measured",
              file=sys.stderr)
        return 3
    result = report(rows, minimum_samples=args.minimum_samples)
    text = json.dumps(result, indent=2, sort_keys=True)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(text)
        print("wrote", args.out)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
