"""Measure the eight rules on real bars, with the rules fixed before the numbers exist.

Every rule, threshold and horizon in this file is stated in
`docs/HORIZON_ALLIN_COST_AND_ENTRY_GATES_PREREGISTRATION.md`, which was committed before
this script ran. Nothing here searches a parameter, and no cell is chosen after the fact:
the instrument list is literal, the horizons are literal, and the pass bars are the ones the
pre-registration set.

What is measured, and what each measurement can and cannot say:

* Cost per trade by holding horizon. The spread of each instrument is taken from the cost
  per R the project already measured on the broker's own feed at the 1h slot
  (`docs/MOMENTUM_1H_RESULT.md`), converted back to a percent of price through the 1h ATR
  it was measured against. Risk per trade at a longer horizon is 1.5 x the ATR of that
  horizon's frame, so the same spread buys a wider stop and therefore fewer R. The Sharpe
  drag is cost_per_r x sqrt(trades per year) / sigma_R, with sigma_R measured from the same
  bars. This is arithmetic on measured inputs, not a backtest: it says what holding longer
  is worth per trade, not whether the forecast is right.
* The swap per night at which the longer horizon stops paying. Swap itself is not
  observable offline (the broker's rate is per account and per day), so the study reports
  the break-even instead of inventing a rate.
* Whether the daily trend gate separates forward returns, whether the volatility tails do,
  which UTC hour is worst, and what a limit one spread inside the market would have filled.
  Each is a conditional distribution over real bars: they measure the rule's information,
  not the strategy's profit.
* The deflated Sharpe of the best cell this study produces, against the project's own trial
  count. A cell that survives nothing is the expected outcome and is reported as such.

The engine's forecast is not in this study. Chronos-3-mini needs its 1.07 GB checkpoint and
about 42 seconds of CPU per inference, so its information coefficient cannot be measured
here; `research/forecast_ic.py` is the path that measures it from the engine's own stored
forecasts, and the pre-registration states the sample it needs.

Usage:
  python3 research/horizon_cost_study.py --data /tmp/tsl --out /tmp/tsl/horizon_study.json
"""
import argparse
import json
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))

from deflated_sharpe import deflated_sharpe  # noqa: E402
from entry_gates import (atr_percent_series, daily_closes, rollover_window,  # noqa: E402
                         trend_state, VOLATILITY_TAIL)
from limit_entry import limit_price, improvement_pct  # noqa: E402

INSTRUMENTS = [
    "EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD",
    "EURJPY", "GBPJPY", "EURCHF", "EURCAD", "AUDJPY", "CADJPY", "CHFJPY", "NZDJPY",
    "XAUUSD", "XAGUSD",
]
METALS_PROXY = {"XAUUSD", "XAGUSD"}

# Measured on the broker's own feed at the 1h slot and reported in
# docs/MOMENTUM_1H_RESULT.md (the app's cost store, 3-bar horizon, 1.5 x ATR stop).
MEASURED_1H_COST_PER_R = {
    "EURUSD": 0.0310, "GBPUSD": 0.0300, "USDJPY": 0.0344, "AUDUSD": 0.0655,
    "USDCAD": 0.0887, "USDCHF": 0.0748, "NZDUSD": 0.1122, "EURJPY": 0.0459,
    "GBPJPY": 0.0411, "EURCHF": 0.1249, "EURCAD": 0.0658, "AUDJPY": 0.0451,
    "CADJPY": 0.0521, "CHFJPY": 0.0579, "NZDJPY": 0.0613, "XAUUSD": 0.0101,
}
STOP_ATR = 1.5
ATR_PERIOD = 14
# horizon name -> (days held, how many bars of the source frame make one horizon bar)
HORIZONS = (("1h", 3.0 / 24.0, 3), ("1d", 1.0, 1), ("3d", 3.0, 3), ("5d", 5.0, 5))
TRADING_DAYS = 252.0
TRIALS = 982


def load_bars(data_dir, instrument, frame):
    path = os.path.join(data_dir, f"bars_{instrument}_{frame}.csv")
    if not os.path.exists(path):
        return []
    rows = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            parts = line.strip().split(",")
            if len(parts) != 5:
                continue
            try:
                rows.append({"t": int(parts[0]), "o": float(parts[1]), "h": float(parts[2]),
                             "l": float(parts[3]), "c": float(parts[4])})
            except ValueError:
                continue
    rows.sort(key=lambda row: row["t"])
    return rows


def aggregate(bars, size):
    """Bars merged `size` at a time: open of the first, high/low of the span, close of the last."""
    out = []
    for index in range(0, len(bars) - size + 1, size):
        chunk = bars[index:index + size]
        out.append({"t": chunk[0]["t"], "o": chunk[0]["o"],
                    "h": max(bar["h"] for bar in chunk), "l": min(bar["l"] for bar in chunk),
                    "c": chunk[-1]["c"]})
    return out


def mean(values):
    return sum(values) / len(values) if values else None


def stdev(values):
    if len(values) < 2:
        return None
    average = mean(values)
    return math.sqrt(sum((value - average) ** 2 for value in values) / (len(values) - 1))


def t_stat(values):
    if len(values) < 2:
        return None
    sd = stdev(values)
    if not sd:
        return None
    return mean(values) / (sd / math.sqrt(len(values)))


def percentile_rank(window, value):
    if not window:
        return 0.5
    below = sum(1 for item in window if item < value)
    equal = sum(1 for item in window if item == value)
    return (below + 0.5 * equal) / len(window)


def atr_percent(bars, period=ATR_PERIOD):
    """Mean ATR(14) as a fraction of the close over the series."""
    series = []
    true_ranges = []
    for index, bar in enumerate(bars):
        previous = bars[index - 1]["c"] if index else bar["c"]
        true_ranges.append(max(bar["h"] - bar["l"], abs(bar["h"] - previous), abs(bar["l"] - previous)))
        if len(true_ranges) < period:
            continue
        series.append((sum(true_ranges[-period:]) / period) / bar["c"])
    return mean(series)


def forward_returns(bars, horizon_bars, step):
    """Return over `horizon_bars`, one per non-overlapping origin."""
    out = []
    for index in range(0, len(bars) - horizon_bars, step):
        start, end = bars[index]["c"], bars[index + horizon_bars]["c"]
        if start > 0 and end > 0:
            out.append((bars[index]["t"], end / start - 1.0))
    return out


def cost_by_horizon(data_dir):
    """Per instrument and horizon: risk per trade, cost per R, trades a year, Sharpe drag."""
    table = {}
    for instrument in INSTRUMENTS:
        hourly = load_bars(data_dir, instrument, "1h")
        daily = load_bars(data_dir, instrument, "1d")
        if not hourly or not daily:
            continue
        atr_hourly = atr_percent(hourly)
        cost_1h = MEASURED_1H_COST_PER_R.get(instrument)
        if atr_hourly is None or cost_1h is None:
            continue
        # The spread the 1h measurement implies: cost per R times the risk it was measured against.
        spread_pct = cost_1h * STOP_ATR * atr_hourly * 100.0
        rows = {}
        for name, days, size in HORIZONS:
            bars = hourly if size == 3 and name == "1h" else aggregate(daily, size)
            atr = atr_percent(bars)
            if atr is None:
                continue
            risk_pct = STOP_ATR * atr * 100.0
            cost_per_r = spread_pct / risk_pct if risk_pct else None
            moves = [value for _stamp, value in forward_returns(bars, size, size)]
            sigma_r = stdev([value * 100.0 / risk_pct for value in moves]) if risk_pct else None
            trades = TRADING_DAYS / days
            drag = (cost_per_r * math.sqrt(trades) / sigma_r
                    if cost_per_r and sigma_r else None)
            rows[name] = {
                "days_held": days,
                "atr_pct": round(atr * 100.0, 4),
                "risk_pct": round(risk_pct, 4),
                "cost_per_r": round(cost_per_r, 4) if cost_per_r else None,
                "trades_per_year": round(trades, 1),
                "sigma_r": round(sigma_r, 3) if sigma_r else None,
                "sharpe_drag_per_year": round(drag, 3) if drag else None,
            }
        table[instrument] = {"spread_pct_implied": round(spread_pct, 5), "horizons": rows,
                             "metals_proxy": instrument in METALS_PROXY}
    return table


def swap_breakeven(table):
    """The swap per night at which a longer horizon stops beating the 1h one, in % per night."""
    out = {}
    for instrument, row in table.items():
        base = row["horizons"].get("1h", {}).get("cost_per_r")
        if base is None:
            continue
        out[instrument] = {}
        for name, _days, _size in HORIZONS:
            cell = row["horizons"].get(name)
            if not cell or cell["cost_per_r"] is None:
                continue
            nights = max(1.0, cell["days_held"])
            # risk_pct is already a percent of price, so the product is a percent of notional
            # per night: the swap charge at which this horizon's saving is spent.
            breakeven = (base - cell["cost_per_r"]) * cell["risk_pct"] / nights
            out[instrument][name] = round(breakeven, 6)
    return out


def trend_gate_information(data_dir):
    """Forward returns by daily trend state: does the gate separate anything?"""
    pooled = {state: [] for state in ("up", "down", "flat")}
    per_instrument = {}
    for instrument in INSTRUMENTS:
        closes = [bar["c"] for bar in load_bars(data_dir, instrument, "1d")]
        if len(closes) < 120:
            continue
        buckets = {state: [] for state in ("up", "down", "flat")}
        for index in range(60, len(closes) - 5):
            state = trend_state(closes[:index + 1])["trend"]
            if state not in buckets:
                continue
            buckets[state].append(closes[index + 3] / closes[index] - 1.0)
        per_instrument[instrument] = {
            state: {"n": len(values), "mean_forward_3d_pct": round(mean(values) * 100.0, 5)
                    if values else None, "t": round(t_stat(values), 2) if values else None}
            for state, values in buckets.items()
        }
        for state, values in buckets.items():
            pooled[state].extend(values)
    total = sum(len(values) for values in pooled.values())
    summary = {}
    for state, values in pooled.items():
        summary[state] = {"n": len(values),
                          "share_pct": round(100.0 * len(values) / total, 2) if total else None,
                          "mean_forward_3d_pct": round(mean(values) * 100.0, 5) if values else None,
                          "t": round(t_stat(values), 2) if values else None}
    difference = None
    if pooled["up"] and pooled["down"]:
        up, down = pooled["up"], pooled["down"]
        spread = mean(up) - mean(down)
        se = math.sqrt((stdev(up) ** 2) / len(up) + (stdev(down) ** 2) / len(down))
        difference = {"up_minus_down_pct": round(spread * 100.0, 5),
                      "t": round(spread / se, 2) if se else None}
    return {"pooled": summary, "up_minus_down": difference, "per_instrument": per_instrument}


def volatility_tail_information(data_dir):
    """Forward 3-day returns by where the entry bar's volatility sits in its own distribution."""
    pooled = {"bottom_tail": [], "middle": [], "top_tail": []}
    for instrument in INSTRUMENTS:
        bars = load_bars(data_dir, instrument, "1d")
        series = atr_percent_series([{"high": bar["h"], "low": bar["l"], "close": bar["c"]}
                                     for bar in bars])
        if len(series) < 260:
            continue
        offset = len(bars) - len(series)
        for index in range(250, len(series) - 3):
            window = series[max(0, index - 250):index]
            rank = percentile_rank(window, series[index])
            bucket = ("bottom_tail" if rank <= VOLATILITY_TAIL
                      else "top_tail" if rank >= 1.0 - VOLATILITY_TAIL else "middle")
            bar_index = offset + index
            if bar_index + 3 >= len(bars):
                continue
            pooled[bucket].append(bars[bar_index + 3]["c"] / bars[bar_index]["c"] - 1.0)
    total = sum(len(values) for values in pooled.values())
    return {bucket: {"n": len(values),
                     "share_pct": round(100.0 * len(values) / total, 2) if total else None,
                     "mean_forward_3d_pct": round(mean(values) * 100.0, 5) if values else None,
                     "abs_mean_pct": round(mean([abs(value) for value in values]) * 100.0, 5)
                     if values else None,
                     "t": round(t_stat(values), 2) if values else None}
            for bucket, values in pooled.items()}


def rollover_information(data_dir):
    """Per UTC hour: how much the market moves and what a one-hour hold returns."""
    hours = {hour: {"moves": [], "ranges": []} for hour in range(24)}
    for instrument in INSTRUMENTS:
        bars = load_bars(data_dir, instrument, "1h")
        for index in range(len(bars) - 1):
            hour = (bars[index]["t"] // 3600) % 24
            if bars[index]["c"] <= 0:
                continue
            hours[hour]["moves"].append(bars[index + 1]["c"] / bars[index]["c"] - 1.0)
            hours[hour]["ranges"].append((bars[index]["h"] - bars[index]["l"]) / bars[index]["c"])
    start, end = rollover_window()
    table = {}
    for hour, values in hours.items():
        moves, ranges = values["moves"], values["ranges"]
        table[str(hour)] = {
            "n": len(moves),
            "mean_1h_return_pct": round(mean(moves) * 100.0, 6) if moves else None,
            "abs_mean_1h_return_pct": round(mean([abs(value) for value in moves]) * 100.0, 5)
            if moves else None,
            "mean_range_pct": round(mean(ranges) * 100.0, 5) if ranges else None,
            "t": round(t_stat(moves), 2) if moves else None,
            "excluded": start <= hour < end,
        }
    worst = max((hour for hour in table if table[hour]["abs_mean_1h_return_pct"] is not None),
                key=lambda hour: table[hour]["abs_mean_1h_return_pct"], default=None)
    positive = [hour for hour in table
                if table[hour]["t"] is not None and table[hour]["t"] > 1.96]
    return {"hours": table, "window_utc": [start, end],
            "excluded_share_pct": round(100.0 * (end - start) / 24.0, 2),
            "largest_absolute_move_hour_utc": int(worst) if worst is not None else None,
            "hours_with_positive_mean_t_above_1_96": sorted(int(hour) for hour in positive)}


def limit_entry_information(data_dir, table):
    """What a limit one spread inside the market fills, and what it misses."""
    attempts = []
    for instrument in INSTRUMENTS:
        bars = load_bars(data_dir, instrument, "1d")
        spread_pct = table.get(instrument, {}).get("spread_pct_implied")
        if not bars or not spread_pct:
            continue
        for index in range(0, len(bars) - 4, 3):
            bar = bars[index]
            following = bars[index + 1]
            for direction in ("BUY", "SELL"):
                limit = limit_price(direction, bar["c"], spread_pct)
                if limit is None:
                    continue
                filled = following["l"] <= limit if direction == "BUY" else following["h"] >= limit
                missed_move = abs(bars[index + 3]["c"] / bar["c"] - 1.0) * 100.0
                attempts.append({"filled": filled,
                                 "improvement_pct": improvement_pct(direction, limit, bar["c"]),
                                 "missed_move_pct": missed_move if not filled else None})
    filled = [row for row in attempts if row["filled"]]
    missed = [row for row in attempts if not row["filled"]]
    return {
        "attempts": len(attempts),
        "filled": len(filled),
        "missed": len(missed),
        "fill_rate_pct": round(100.0 * len(filled) / len(attempts), 2) if attempts else None,
        "mean_improvement_pct": round(mean([row["improvement_pct"] for row in filled]), 6)
        if filled else None,
        "mean_missed_move_pct": round(mean([row["missed_move_pct"] for row in missed]), 6)
        if missed else None,
        "note": "one spread inside the market, filled by the next daily bar, non-overlapping "
                "three-day windows; a miss is counted, never dropped",
    }


def best_cell_deflation(data_dir):
    """The best cell this study produces, deflated for the trials the project has run."""
    cells = []
    for instrument in INSTRUMENTS:
        bars = load_bars(data_dir, instrument, "1d")
        if len(bars) < 200:
            continue
        moves = [value for _stamp, value in forward_returns(bars, 3, 3)]
        if len(moves) < 50:
            continue
        sd = stdev(moves)
        if not sd:
            continue
        cells.append({"cell": instrument + ":long_3d", "n": len(moves),
                      "mean_pct": mean(moves) * 100.0, "sr": mean(moves) / sd,
                      "t": t_stat(moves)})
        cells.append({"cell": instrument + ":short_3d", "n": len(moves),
                      "mean_pct": -mean(moves) * 100.0, "sr": -mean(moves) / sd,
                      "t": -t_stat(moves) if t_stat(moves) is not None else None})
    if not cells:
        return None
    best = max(cells, key=lambda cell: cell["sr"])
    sharpes = [cell["sr"] for cell in cells]
    variance = stdev(sharpes) ** 2 if len(sharpes) > 1 else 0.0
    deflated = deflated_sharpe(best["sr"], best["n"], trials=TRIALS,
                               trial_sr_variance=variance)
    return {"best_cell": best, "cells_scored": len(cells),
            "trial_sr_variance": round(variance, 8),
            "deflated": deflated,
            "note": "the best long/short cell over the instrument list, deflated against "
                    f"{TRIALS} trials; a positive raw Sharpe here is the maximum of "
                    f"{len(cells)} draws, not an edge"}


def summarise(table):
    """The pooled rows the report quotes: mean cost per R and Sharpe drag per horizon."""
    out = {}
    for name, _days, _size in HORIZONS:
        costs = [row["horizons"][name]["cost_per_r"] for row in table.values()
                 if name in row["horizons"] and row["horizons"][name]["cost_per_r"] is not None]
        drags = [row["horizons"][name]["sharpe_drag_per_year"] for row in table.values()
                 if name in row["horizons"] and row["horizons"][name]["sharpe_drag_per_year"] is not None]
        out[name] = {
            "instruments": len(costs),
            "mean_cost_per_r": round(mean(costs), 4) if costs else None,
            "median_cost_per_r": round(sorted(costs)[len(costs) // 2], 4) if costs else None,
            "mean_sharpe_drag_per_year": round(mean(drags), 3) if drags else None,
            "median_sharpe_drag_per_year": round(sorted(drags)[len(drags) // 2], 3) if drags else None,
        }
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default="/tmp/tsl")
    parser.add_argument("--out", default="")
    args = parser.parse_args()
    table = cost_by_horizon(args.data)
    report = {
        "data_dir": args.data,
        "instruments": sorted(table),
        "measured_1h_cost_per_r_source": "docs/MOMENTUM_1H_RESULT.md",
        "cost_by_horizon": table,
        "pooled": summarise(table),
        "swap_breakeven_pct_per_night": swap_breakeven(table),
        "trend_gate": trend_gate_information(args.data),
        "volatility_tail": volatility_tail_information(args.data),
        "rollover": rollover_information(args.data),
        "limit_entries": limit_entry_information(args.data, table),
        "deflation": best_cell_deflation(args.data),
    }
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.out:
        os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(text)
        print("wrote", args.out)
    print(json.dumps({key: report[key] for key in ("pooled", "limit_entries")}, indent=2))
    print(json.dumps(report["trend_gate"]["pooled"], indent=2))
    print(json.dumps(report["trend_gate"]["up_minus_down"], indent=2))
    print(json.dumps(report["volatility_tail"], indent=2))
    print(json.dumps({key: value for key, value in report["rollover"].items() if key != "hours"}, indent=2))
    print(json.dumps(report["deflation"], indent=2))


if __name__ == "__main__":
    main()
