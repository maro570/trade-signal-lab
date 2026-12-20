"""The pre-registered slow daily-trend test, run as declared.

Rules, universe, sizing, cost model, split and pass bars are fixed in
`docs/SLOW_TREND_DAILY_PREREGISTRATION.md`, committed before this file ran. Nothing here
searches a parameter, chooses a window or selects a cell: the universe is literal, the
lookbacks are literal, and the two entry definitions are the two the pre-registration names.

Two definitions, both on the same weekly grid and the same volatility sizing:

* **A, time-series momentum (primary).** Mean of the 63, 126 and 252-day returns; long when
  positive, short when negative.
* **B, Donchian (secondary).** 55-day breakout entry, 20-day opposite extreme exits, position
  carried between signals.

P&L is the sum of `weight x daily return` over the holding week, weights lagged one bar, and
turnover pays the measured spread at each rebalance. Everything is reported gross and net.

Usage:
  python3 research/yahoo_bars_pull.py /tmp/tsl 1d20,1h
  python3 research/slow_trend_daily.py --data /tmp/tsl --out /tmp/tsl/slow_trend_daily.json
"""
import argparse
import bisect
import json
import math
import os
import statistics
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))

from deflated_sharpe import deflated_sharpe  # noqa: E402

FX = [
    "EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD",
    "EURJPY", "GBPJPY", "EURCHF", "EURCAD", "EURGBP", "EURAUD", "EURNZD",
    "GBPAUD", "GBPCAD", "GBPCHF", "GBPNZD", "AUDJPY", "CADJPY", "CHFJPY",
    "NZDJPY", "AUDCAD", "AUDCHF", "AUDNZD", "CADCHF", "NZDCAD", "NZDCHF",
]
METALS = ["XAUUSD", "XAGUSD"]
ENERGY = ["USOIL", "UKOIL"]
CRYPTO = ["BTCUSD", "ETHUSD"]
UNIVERSE = FX + METALS + ENERGY + CRYPTO
CLASS_OF = {**{name: "fx" for name in FX}, **{name: "metal" for name in METALS},
            **{name: "energy" for name in ENERGY}, **{name: "crypto" for name in CRYPTO}}

LOOKBACKS = (63, 126, 252)
VOL_WINDOW = 60
DONCHIAN_ENTRY = 55
DONCHIAN_EXIT = 20
POSITION_CAP_MULTIPLE = 4.0
MIN_BARS = 300
SPLIT = "2016-01-01"
# The app's measured 1h cost per R, from docs/MOMENTUM_1H_RESULT.md.
MEASURED_1H_COST_PER_R = {
    "EURUSD": 0.0310, "GBPUSD": 0.0300, "USDJPY": 0.0344, "AUDUSD": 0.0655,
    "USDCAD": 0.0887, "USDCHF": 0.0748, "NZDUSD": 0.1122, "EURJPY": 0.0459,
    "GBPJPY": 0.0411, "EURCHF": 0.1249, "EURCAD": 0.0658, "AUDJPY": 0.0451,
    "CADJPY": 0.0521, "CHFJPY": 0.0579, "NZDJPY": 0.0613, "XAUUSD": 0.0101,
}
STOP_ATR = 1.5
ATR_PERIOD = 14
TRIALS = 985  # 981 configurations + the four originals named in the course review


def load_daily(path):
    rows = []
    with open(path) as handle:
        for line in handle:
            parts = line.strip().split(",")
            if len(parts) != 5:
                continue
            try:
                rows.append((int(parts[0]), float(parts[4])))
            except ValueError:
                continue
    rows.sort()
    return rows


def median_atr_pct(path):
    """Median ATR(14) as a percent of price, from an hourly series, for the spread derivation."""
    bars = []
    with open(path) as handle:
        for line in handle:
            parts = line.strip().split(",")
            if len(parts) != 5:
                continue
            try:
                bars.append((float(parts[2]), float(parts[3]), float(parts[4])))
            except ValueError:
                continue
    ranges = []
    for index, (high, low, close) in enumerate(bars):
        previous = bars[index - 1][2] if index else close
        ranges.append(max(high - low, abs(high - previous), abs(low - previous)))
    values = []
    for index in range(ATR_PERIOD, len(ranges)):
        window = ranges[index - ATR_PERIOD:index]
        close = bars[index][2]
        if close > 0:
            values.append(sum(window) / ATR_PERIOD / close * 100.0)
    return statistics.median(values[-250:]) if values else None


def spread_table(data_dir):
    """Measured spread per instrument, and the class proxy for the rest."""
    measured, classes = {}, {}
    for name, cost in MEASURED_1H_COST_PER_R.items():
        path = os.path.join(data_dir, f"bars_{name}_1h.csv")
        if not os.path.exists(path):
            continue
        atr = median_atr_pct(path)
        if not atr:
            continue
        measured[name] = round(cost * STOP_ATR * atr, 6)
        classes.setdefault(CLASS_OF.get(name, "fx"), []).append(measured[name])
    fx_median = statistics.median(classes["fx"])
    proxy = {"fx": fx_median,
             "metal": statistics.median(classes["metal"]) if classes.get("metal") else fx_median,
             "energy": fx_median, "crypto": fx_median}
    table = {}
    for name in UNIVERSE:
        if name in measured:
            table[name] = {"spread_pct": measured[name], "source": "measured_1h_cost_store"}
        else:
            table[name] = {"spread_pct": proxy[CLASS_OF[name]],
                           "source": "class_proxy:" + CLASS_OF[name]}
    return table


def weekly_grid(dates):
    """The last weekday of each ISO week, in order, from the calendar the data has."""
    last_of_week = {}
    for date in dates:
        stamp = datetime.fromtimestamp(date, timezone.utc).date()
        if stamp.weekday() >= 5:
            continue
        key = stamp.isocalendar()[:2]
        last_of_week[key] = date
    return sorted(last_of_week.values())


def tsm_direction(closes, index):
    if index < LOOKBACKS[-1]:
        return 0
    returns = [closes[index] / closes[index - lookback] - 1.0 for lookback in LOOKBACKS]
    average = sum(returns) / len(returns)
    return 1 if average > 0 else -1 if average < 0 else 0


def donchian_state(closes, index, previous):
    if index < DONCHIAN_ENTRY + 1:
        return 0
    window = closes[index - DONCHIAN_ENTRY:index]
    high, low = max(window), min(window)
    exit_window = closes[index - DONCHIAN_EXIT:index]
    exit_high, exit_low = max(exit_window), min(exit_window)
    # Exits first: a long that closes under the 20-day low is out, even when that same close
    # is also under the 55-day low. The Turtle rule exits on the shorter extreme and re-enters
    # on the next breakout, rather than reversing on one bar.
    state = previous
    if state == 1 and closes[index] < exit_low:
        state = 0
    elif state == -1 and closes[index] > exit_high:
        state = 0
    elif state <= 0 and closes[index] > high:
        state = 1
    elif state >= 0 and closes[index] < low:
        state = -1
    return state


def volatility(closes, index):
    if index < VOL_WINDOW:
        return None
    window = closes[index - VOL_WINDOW:index + 1]
    logs = [math.log(window[i] / window[i - 1]) for i in range(1, len(window))
            if window[i - 1] > 0 and window[i] > 0]
    if len(logs) < 2:
        return None
    return statistics.stdev(logs) * math.sqrt(252)


def last_index_at_or_before(stamps, day):
    """The instrument's own most recent bar at or before the rebalance date.

    A weekly grid built from every instrument's calendar lands on a Sunday when crypto is in
    the book, and a Sunday is not a bar for anything that trades Monday to Friday. Reading the
    last close at or before the rebalance date is what a weekly rebalance actually does, and it
    keeps a weekend from silently emptying the FX book.
    """
    position = bisect.bisect_right(stamps, day) - 1
    if position < 0:
        return None
    return position if day - stamps[position] <= 7 * 86400 else None


def weights_for(day, series, index_of, kind, states, stamps):
    """Volatility-scaled, gross-1.0 weights for one rebalance date."""
    raw = {}
    for name, closes in series.items():
        index = last_index_at_or_before(stamps[name], day)
        if index is None:
            continue
        if kind == "tsm":
            direction = tsm_direction(closes, index)
        else:
            direction = donchian_state(closes, index, states.get(name, 0))
            states[name] = direction
        vol = volatility(closes, index)
        if not direction or not vol:
            continue
        raw[name] = direction * (1.0 / vol)
    if not raw:
        return {}
    gross = sum(abs(value) for value in raw.values())
    weights = {name: value / gross for name, value in raw.items()}
    cap = POSITION_CAP_MULTIPLE / max(len(weights), 1)
    capped = {name: math.copysign(min(abs(value), cap), value)
              for name, value in weights.items()}
    gross = sum(abs(value) for value in capped.values())
    return {name: value / gross for name, value in capped.items()} if gross else {}


def run(kind, series, index_of, rebalances, dates, spreads, cost_multiplier, stamps):
    states, previous, out = {}, {}, []
    for position, day in enumerate(rebalances):
        weights = weights_for(day, series, index_of, kind, states, stamps)
        turnover = 0.0
        for name in set(weights) | set(previous):
            change = abs(weights.get(name, 0.0) - previous.get(name, 0.0))
            if change:
                turnover += change * spreads[name]["spread_pct"] / 100.0 * cost_multiplier
        end = rebalances[position + 1] if position + 1 < len(rebalances) else dates[-1]
        gross_return = 0.0
        for name, weight in weights.items():
            closes = series[name]
            indices = index_of[name]
            # The bars of the holding week, taken by index so the loop is over the week's
            # own bars and not over the whole calendar for every instrument.
            start = last_index_at_or_before(stamps[name], day)
            stop = bisect.bisect_right(stamps[name], end) - 1
            if start is None or stop <= start:
                continue
            for index in range(start + 1, stop + 1):
                gross_return += weight * (closes[index] / closes[index - 1] - 1.0)
        out.append({"start": day, "end": end, "gross": gross_return, "cost": turnover,
                    "positions": len(weights), "net": gross_return - turnover})
        previous = weights
    return out


def stats(periods):
    """Annualised statistics from a list of weekly periods."""
    if not periods:
        return {}
    net = [period["net"] for period in periods]
    gross = [period["gross"] for period in periods]
    cost = [period["cost"] for period in periods]
    mean, stdev = statistics.mean(net), statistics.stdev(net)
    mean_gross = statistics.mean(gross)
    weeks = len(net)
    equity, peak, drawdown = 1.0, 1.0, 0.0
    for value in net:
        equity *= 1.0 + value
        peak = max(peak, equity)
        drawdown = max(drawdown, (peak - equity) / peak)
    return {
        "weeks": weeks,
        "mean_net_weekly_pct": round(100 * mean, 4),
        "mean_gross_weekly_pct": round(100 * mean_gross, 4),
        "mean_cost_weekly_pct": round(100 * statistics.mean(cost), 4),
        "annualised_return_net_pct": round(100 * mean * 52, 2),
        "annualised_vol_pct": round(100 * stdev * math.sqrt(52), 2),
        "sharpe_net": round(mean / stdev * math.sqrt(52), 3) if stdev else None,
        "sharpe_gross": round(mean_gross / statistics.stdev(gross) * math.sqrt(52), 3)
        if len(set(gross)) > 1 else None,
        "t_stat": round(mean / (stdev / math.sqrt(weeks)), 2) if stdev else None,
        "max_drawdown_pct": round(100 * drawdown, 2),
        "total_net_pct": round(100 * (equity - 1.0), 2),
        "total_cost_pct": round(100 * sum(cost), 2),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default="/tmp/tsl")
    parser.add_argument("--out", default="/tmp/tsl/slow_trend_daily.json")
    args = parser.parse_args()

    series, index_of, stamps, excluded = {}, {}, {}, {}
    for name in UNIVERSE:
        path = os.path.join(args.data, f"bars_{name}_1d20.csv")
        if not os.path.exists(path):
            excluded[name] = "no daily series"
            continue
        bars = load_daily(path)
        if len(bars) < MIN_BARS:
            excluded[name] = f"only {len(bars)} bars"
            continue
        series[name] = [close for _, close in bars]
        index_of[name] = {stamp: index for index, (stamp, _) in enumerate(bars)}
        stamps[name] = [stamp for stamp, _ in bars]
    dates = sorted({stamp for name in series for stamp in index_of[name]})
    rebalances = weekly_grid(dates)
    spreads = spread_table(args.data)
    split = int(datetime(2016, 1, 1, tzinfo=timezone.utc).timestamp())

    result = {"universe": len(series), "excluded": excluded, "spreads": spreads,
              "split": SPLIT, "trials": TRIALS, "lookbacks": LOOKBACKS,
              "definitions": {}}
    for kind in ("tsm", "donchian"):
        for multiplier, label in ((1.0, "cost"), (2.0, "cost_x2")):
            periods = run(kind, series, index_of, rebalances, dates, spreads, multiplier, stamps)
            out = [period for period in periods if period["start"] >= split]
            insample = [period for period in periods if period["start"] < split]
            middle = out[len(out) // 2]["start"] if out else split
            first = [period for period in out if period["start"] < middle]
            second = [period for period in out if period["start"] >= middle]
            block = {"all": stats(periods), "in_sample": stats(insample),
                     "out_of_sample": stats(out),
                     "oos_first_half": stats(first), "oos_second_half": stats(second)}
            if label == "cost":
                oos = block["out_of_sample"]
                block["deflated"] = deflated_sharpe(
                    oos["mean_net_weekly_pct"] / 100.0 / (oos["annualised_vol_pct"] / 100.0
                                                          / math.sqrt(52)),
                    oos["weeks"], trials=TRIALS, trial_sr_variance=1.0)
            result["definitions"].setdefault(kind, {})[label] = block

    # The three single lookbacks, as declared cells, out of sample only.
    singles = {}
    for lookback in LOOKBACKS:
        globals()["LOOKBACKS"] = (lookback,)
        periods = run("tsm", series, index_of, rebalances, dates, spreads, 1.0, stamps)
        out = [period for period in periods if period["start"] >= split]
        singles[str(lookback)] = stats(out)
    globals()["LOOKBACKS"] = (63, 126, 252)
    result["single_lookbacks"] = singles

    # Diagnostic, not a pass or a fail: the same rule run on each instrument alone, out of
    # sample. It answers whether the book is flat because the signal is absent everywhere or
    # because 34 positions cancel each other out.
    per_instrument = {}
    for name in series:
        one = {name: series[name]}
        periods = run("tsm", one, {name: index_of[name]}, rebalances, dates, spreads, 1.0,
                      {name: stamps[name]})
        out = [period for period in periods if period["start"] >= split]
        per_instrument[name] = stats(out).get("sharpe_net")
    values = [value for value in per_instrument.values() if value is not None]
    result["diagnostics"] = {
        "single_instrument_oos_sharpe": per_instrument,
        "positive": sum(1 for value in values if value > 0),
        "of": len(values),
        "median": round(statistics.median(values), 3),
    }

    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, sort_keys=True, default=str)
    print(json.dumps({"universe": result["universe"], "excluded": excluded,
                      "tsm": result["definitions"]["tsm"]["cost"],
                      "donchian": result["definitions"]["donchian"]["cost"],
                      "singles": singles}, indent=2, default=str)[:6000])


if __name__ == "__main__":
    main()
