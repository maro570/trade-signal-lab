"""The cost census: where the spread is small enough for a directional edge to survive.

Every result this project has produced ends in the same place. The gross hit rate at a 1.33
target is 42.9%, which is what random entries give, and break-even for 1.33:1 is 42.9%. So
the gross result is zero and the cost is the whole loss. No engine, factor or timing rule can
pay that in a cell where the spread eats a quarter of the stop.

This module answers the question that decides the rest: does a cell exist - an instrument, a
frame, an hour of the day, a volatility bucket - where the spread is small enough, relative to
the stop the app would place, that a directional trade with the app's own target could clear
its cost? It is read-only over the feed store. It places no order, changes no weight and
imports no strategy.

Two numbers make a cell. The cost is measured, not estimated: `cost_probe` records the spread
the account actually paid beside the bar, so cost per R is the spread divided by 1.5 x ATR,
the stop `auto_live.compute_levels` places. The move is measured from the same bars: how far
price went in the trade's favour before the stop, over the holding horizon the system uses,
in R.

A cell passes when the median cost is at most 0.10R and the favourable excursion reaches the
1.33R target; the pass has to hold in a later week than the one that chose the cell. A census
in which no cell is under 0.25R anywhere closes the directional programme honestly instead of
after six more months of searching.

The store holds two kinds of row and they answer different halves. A live row carries the
measured spread, so it is the only row that can price a cell. A backfilled row carries the
bar and no quote, so it is the only row that can measure the move. A cell whose cost rests on
one reading says so: `cost_samples` travels with every number, and a cell with too few is
reported as insufficient rather than as cheap.
"""
from __future__ import annotations

import json
import math
import os
import statistics
import sys
from typing import Any, Iterable

import cost_probe
import deflated_sharpe
import holding_horizon

# The app's own levels, from auto_live.compute_levels: stop 1.5 x ATR, target 2.0 x ATR, so
# one R is 1.5 x ATR and the target is 1.33R. Quoted, not re-derived: a census that used a
# different stop would price a trade the app does not place.
STOP_ATR_MULTIPLE = cost_probe.STOP_ATR_MULTIPLE
TARGET_R = 2.0 / 1.5
ATR_PERIOD = 14
MIN_ATR_BARS = 15

# The pre-registered bar for a cell. These are the numbers the decision is taken against and
# they are not moved to make a cell pass.
PASS_COST_R = 0.10
FAIL_COST_R = 0.25
MIN_CELL_COST_SAMPLES = 3        # a median of two readings is not a median
MIN_CELL_TRADES = 30             # a hit rate from fewer trades is not a hit rate
VOL_BUCKETS = ("low", "mid", "high")

TARGET, STOP, TIMEOUT = "target", "stop", "timeout"


def _bars_by_slot(path=None) -> dict[tuple[str, str], list[dict[str, Any]]]:
    """The stored bars per slot, oldest first, one entry per bar timestamp."""
    db = cost_probe._connect(path)
    try:
        rows = [dict(row) for row in db.execute(
            "SELECT instrument, timeframe, bar_ts, bar_open, bar_high, bar_low, bar_close"
            " FROM feed_cost_samples WHERE bar_ts IS NOT NULL AND bar_close IS NOT NULL"
            " ORDER BY instrument, timeframe, bar_ts")]
    finally:
        db.close()
    out: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in rows:
        key = (row["instrument"], row["timeframe"])
        bars = out.setdefault(key, [])
        if bars and bars[-1]["bar_ts"] == row["bar_ts"]:
            continue
        try:
            bars.append({"bar_ts": int(row["bar_ts"]),
                         "open": float(row["bar_open"]), "high": float(row["bar_high"]),
                         "low": float(row["bar_low"]), "close": float(row["bar_close"])})
        except (TypeError, ValueError):
            continue
    return out


def _cost_rows(path=None) -> list[dict[str, Any]]:
    """The rows that carry a measured spread, which are the only rows that can price a cell."""
    db = cost_probe._connect(path)
    try:
        rows = [dict(row) for row in db.execute(
            "SELECT instrument, timeframe, sampled_at, utc_hour, spread_pct, stop_pct,"
            " cost_per_r FROM feed_cost_samples WHERE cost_per_r IS NOT NULL"
            " AND spread_pct IS NOT NULL AND stop_pct IS NOT NULL")]
    finally:
        db.close()
    return rows


def atr_pct(bars: list[dict[str, Any]], index: int, *, period: int = ATR_PERIOD,
            multiple: float = STOP_ATR_MULTIPLE) -> float | None:
    """The stop the app would place at this bar, as a percent of price: 1.5 x ATR / entry.

    The same arithmetic as `auto_live.atr` and `cost_probe.stop_pct_from_candles`, read over
    the window that ends at this bar rather than at the newest one, so a bar from last week is
    priced with last week's volatility and not today's.
    """
    if index + 1 < MIN_ATR_BARS:
        return None
    window = bars[max(0, index - period):index + 1]
    trs = []
    for position, bar in enumerate(window):
        previous = window[position - 1]["close"] if position else bar["close"]
        trs.append(max(bar["high"] - bar["low"], abs(bar["high"] - previous),
                       abs(bar["low"] - previous)))
    distance = sum(trs[-period:]) / min(period, len(trs))
    entry = bars[index]["close"]
    if not entry or entry <= 0 or distance <= 0 or not math.isfinite(distance):
        return None
    return distance * multiple / entry * 100.0


def path_outcome(bars: list[dict[str, Any]], index: int, stop_pct: float, *,
                 target_r: float = TARGET_R, horizon_seconds: int) -> dict[str, Any] | None:
    """What a trade entered at this bar's close would have done, both directions.

    The trade is followed bar by bar until the target, the stop, or the horizon ends it. A
    bar that touches both the target and the stop is counted as the stop: the intrabar path
    is unknown, and the cheap assumption is the one that flatters the answer.

    Both directions are scored because the system's direction has no measured edge - 42.9%
    at a 1.33 target is the random rate - so the honest expectation is their average, not
    the better one.
    """
    entry = bars[index]["close"]
    if not entry or entry <= 0 or stop_pct is None or stop_pct <= 0:
        return None
    stop = entry * stop_pct / 100.0
    target = stop * target_r
    deadline = bars[index]["bar_ts"] + int(horizon_seconds)
    out = {"bar_ts": bars[index]["bar_ts"], "entry": entry, "stop_pct": stop_pct}
    for side, sign in (("long", 1.0), ("short", -1.0)):
        best = 0.0
        result = TIMEOUT
        last_close = entry
        for bar in bars[index + 1:]:
            if bar["bar_ts"] > deadline:
                break
            favourable = (bar["high"] - entry) if sign > 0 else (entry - bar["low"])
            adverse = (entry - bar["low"]) if sign > 0 else (bar["high"] - entry)
            best = max(best, favourable)
            last_close = bar["close"]
            if adverse >= stop:
                result = STOP
                break
            if favourable >= target:
                result = TARGET
                break
        out[side] = result
        out[f"{side}_mfe_r"] = round(best / stop, 4)
        # Where the horizon left it, in R, so a timeout is scored by its own result instead
        # of being thrown away or counted as a loss.
        out[f"{side}_timeout_r"] = round(sign * (last_close - entry) / stop, 4)
    out["mfe_r"] = round((out["long_mfe_r"] + out["short_mfe_r"]) / 2.0, 4)
    return out


def vol_bucket(stop_pct: float, reference: Iterable[float]) -> str:
    """Which third of this slot's own volatility this bar sits in.

    Relative, because an absolute threshold would put every gold bar in the top bucket and
    every FX bar in the bottom one, and the question is whether cost behaves differently
    inside one instrument, not between instruments.
    """
    values = sorted(float(value) for value in reference if value and value > 0)
    if len(values) < 3 or stop_pct is None or stop_pct <= 0:
        return "unknown"
    low, high = values[len(values) // 3], values[(2 * len(values)) // 3]
    if stop_pct <= low:
        return "low"
    if stop_pct <= high:
        return "mid"
    return "high"


def _median(values: Iterable[float]) -> float | None:
    kept = [float(value) for value in values if value is not None and math.isfinite(value)]
    return round(statistics.median(kept), 6) if kept else None


def _breakeven_hit_rate(cost_r: float, target_r: float = TARGET_R) -> float:
    """The hit rate at which a 1R loss / target_r win pays exactly its cost."""
    return (1.0 + float(cost_r)) / (1.0 + float(target_r))


def _sharpe(outcomes: list[float]) -> tuple[float, float, float]:
    """Per-observation Sharpe and the series' own skew and kurtosis, for the deflation."""
    n = len(outcomes)
    if n < 3:
        return 0.0, 0.0, 3.0
    mean = sum(outcomes) / n
    variance = sum((value - mean) ** 2 for value in outcomes) / (n - 1)
    if variance <= 0:
        return 0.0, 0.0, 3.0
    sd = math.sqrt(variance)
    skew = sum(((value - mean) / sd) ** 3 for value in outcomes) / n
    kurt = sum(((value - mean) / sd) ** 4 for value in outcomes) / n
    return mean / sd, skew, kurt


def _entry_rows(bars: list[dict[str, Any]], timeframe: str, *, horizon_seconds: int,
                since: int | None = None, until: int | None = None) -> list[dict[str, Any]]:
    """Every bar of a slot that could have been entered, with what the trade would have done.

    A bar whose horizon reaches past the last stored bar is dropped: a trade that was never
    followed to its end is not evidence about how it ended. Bars are otherwise kept even
    across a weekend gap, because a position held for three days does cross one.
    """
    if not bars:
        return []
    last_ts = bars[-1]["bar_ts"]
    rows = []
    for index in range(len(bars)):
        bar_ts = bars[index]["bar_ts"]
        if since is not None and bar_ts < since:
            continue
        if until is not None and bar_ts >= until:
            continue
        stop_pct = atr_pct(bars, index)
        if stop_pct is None:
            continue
        if bar_ts + horizon_seconds > last_ts:
            continue
        outcome = path_outcome(bars, index, stop_pct, horizon_seconds=horizon_seconds)
        if outcome is None:
            continue
        outcome["timeframe"] = timeframe
        outcome["utc_hour"] = int((bar_ts // 3600) % 24)
        rows.append(outcome)
    return rows


def _r_outcome(outcome: dict[str, Any], side: str, target_r: float = TARGET_R) -> float:
    """The trade's result in R: the target, the stop, or where the horizon left it."""
    result = outcome[side]
    if result == TARGET:
        return target_r
    if result == STOP:
        return -1.0
    return float(outcome.get(f"{side}_timeout_r") or 0.0)


def _cell_summary(rows: list[dict[str, Any]], cost: float | None, *,
                  cost_samples: int, cost_basis: str, target_r: float = TARGET_R) -> dict[str, Any]:
    """One cell: what it costs, how often the target arrives, and what that leaves."""
    wins = (sum(1 for row in rows if row["long"] == TARGET)
            + sum(1 for row in rows if row["short"] == TARGET)) / (2.0 * len(rows))
    series = [(_r_outcome(row, "long", target_r) + _r_outcome(row, "short", target_r)) / 2.0
              for row in rows]
    breakeven = None if cost is None else _breakeven_hit_rate(cost, target_r)
    net = None if cost is None else round(wins * target_r - (1.0 - wins) - cost, 6)
    return {
        "trades": len(rows),
        "target_rate": round(wins, 4),
        "median_mfe_r": _median(row["mfe_r"] for row in rows),
        "p90_mfe_r": (round(sorted(row["mfe_r"] for row in rows)[int(0.9 * (len(rows) - 1))], 4)
                      if rows else None),
        "median_cost_r": None if cost is None else round(cost, 6),
        "cost_samples": int(cost_samples),
        "cost_basis": cost_basis,
        "breakeven_hit_rate": None if breakeven is None else round(breakeven, 4),
        "net_r_per_trade": net,
        "_series": series,
    }


def _cost_lookup(rows: list[dict[str, Any]]) -> dict[tuple, list[dict[str, Any]]]:
    """The measured rows, indexed by every level the census asks a price at."""
    index: dict[tuple, list[dict[str, Any]]] = {}
    for row in rows:
        keys = [(row["instrument"], row["timeframe"], int(row["utc_hour"])),
                (row["instrument"], row["timeframe"])]
        for key in keys:
            index.setdefault(key, []).append(row)
    return index


def census(path=None, *, since: int | None = None, until: int | None = None,
           horizon_days: int | None = None, min_trades: int = MIN_CELL_TRADES,
           levels: tuple[str, ...] = ("slot", "hour", "cell")) -> dict[str, Any]:
    """Every instrument, frame, hour and volatility bucket, priced and scored.

    Cost is resolved from the most specific level that holds enough measured readings to a
    median, and the level it came from travels with the cell: a price borrowed from the whole
    slot is not the same claim as one measured in that hour, and the report has to say which.
    """
    days = holding_horizon.horizon_days(horizon_days)
    horizon_seconds = int(days) * 86400
    bars = _bars_by_slot(path)
    cost_index = _cost_lookup(_cost_rows(path))
    out: dict[str, Any] = {"horizon_days": int(days), "levels": {}, "coverage": {}}
    for level in levels:
        out["levels"][level] = []
    coverage = out["coverage"]
    for (instrument, timeframe), series in sorted(bars.items()):
        if timeframe not in ("1m", "5m", "15m", "1h", "4h"):
            continue
        entries = _entry_rows(series, timeframe, horizon_seconds=horizon_seconds,
                              since=since, until=until)
        if not entries:
            coverage[f"{instrument}|{timeframe}"] = {"bars": len(series), "trades": 0,
                                                     "reason": "no_complete_window"}
            continue
        reference = [entry["stop_pct"] for entry in entries]
        for entry in entries:
            entry["vol_bucket"] = vol_bucket(entry["stop_pct"], reference)
        coverage[f"{instrument}|{timeframe}"] = {
            "bars": len(series), "trades": len(entries),
            "oldest_bar_ts": series[0]["bar_ts"], "newest_bar_ts": series[-1]["bar_ts"]}
        groups: dict[tuple, list[dict[str, Any]]] = {}
        for entry in entries:
            if "slot" in levels:
                groups.setdefault(("slot", instrument, timeframe), []).append(entry)
            if "hour" in levels:
                groups.setdefault(("hour", instrument, timeframe, entry["utc_hour"]),
                                  []).append(entry)
            if "cell" in levels:
                groups.setdefault(("cell", instrument, timeframe, entry["utc_hour"],
                                   entry["vol_bucket"]), []).append(entry)
        for key, rows in groups.items():
            name, inst, frame = key[0], key[1], key[2]
            hour = key[3] if len(key) > 3 and isinstance(key[3], int) else None
            bucket = key[4] if len(key) > 4 else None
            cost, samples, basis = None, 0, "absent"
            candidates = []
            if bucket is not None and hour is not None:
                candidates.append(((inst, frame, hour), "hour"))
            candidates.append(((inst, frame), "slot"))
            for lookup, label in candidates:
                readings = [row for row in cost_index.get(lookup, [])
                            if bucket is None or vol_bucket(row.get("stop_pct"), reference) == bucket]
                if len(readings) >= MIN_CELL_COST_SAMPLES:
                    cost = _median(row["cost_per_r"] for row in readings)
                    samples = len(readings)
                    basis = label
                    break
            if cost is None:
                readings = cost_index.get((inst, frame), [])
                if readings:
                    cost, samples = _median(row["cost_per_r"] for row in readings), len(readings)
                    basis = "slot_thin"
            summary = _cell_summary(rows, cost, cost_samples=samples, cost_basis=basis)
            summary.update({"level": name, "instrument": inst, "timeframe": frame,
                            "utc_hour": hour, "vol_bucket": bucket})
            summary["pass"] = bool(
                cost is not None and cost <= PASS_COST_R and summary["trades"] >= min_trades
                and samples >= MIN_CELL_COST_SAMPLES
                and (summary["median_mfe_r"] or 0) >= TARGET_R)
            out["levels"][name].append(summary)
    _deflate(out)
    out["verdict"] = _verdict(out)
    return out


def _deflate(out: dict[str, Any]) -> None:
    """Deflate every cell that looks good by the number of cells that were looked at.

    The number of trials is the count of cells that were actually scored, not a remembered
    constant: this census tried every one of them, so every one of them is a trial.
    """
    for name, cells in out["levels"].items():
        scored = [cell for cell in cells if cell["trades"] >= MIN_CELL_TRADES]
        sharpes = []
        for cell in scored:
            sr, _, _ = _sharpe(cell["_series"])
            sharpes.append(sr)
        # A Sharpe is deflated against the spread of the trials it competed with, and one
        # degenerate series (every trade a winner, zero variance) would otherwise set that
        # spread to infinity and make every deflation meaningless. Sharpes outside a range no
        # real trade series reaches are dropped before the variance is taken, and the result is
        # capped, so the deflation stays a deflation instead of an arithmetic accident.
        sane = [value for value in sharpes if math.isfinite(value) and abs(value) <= 5.0]
        variance = statistics.pvariance(sane) if len(sane) > 1 else 1.0
        variance = min(variance, 4.0)
        trials = max(1, len(scored))
        for cell in cells:
            sr, skew, kurt = _sharpe(cell["_series"])
            cell["sharpe"] = round(sr, 4)
            if cell["pass"] and cell["trades"] >= MIN_CELL_TRADES and trials > 1:
                try:
                    verdict = deflated_sharpe.deflated_sharpe(
                        sr, len(cell["_series"]), trials=trials,
                        trial_sr_variance=variance or 1.0, skew=skew, kurtosis=kurt)
                except ValueError:
                    verdict = {"verdict": "not_deflatable"}
                cell["deflated"] = verdict


def _verdict(out: dict[str, Any]) -> dict[str, Any]:
    """The census's own answer: is there a cell, and is anywhere even close."""
    cells = [cell for cell in out["levels"].get("cell", [])
             if cell["median_cost_r"] is not None and cell["cost_basis"] != "slot_thin"
             and cell["trades"] >= MIN_CELL_TRADES]
    slots = [cell for cell in out["levels"].get("slot", []) if cell["median_cost_r"] is not None]
    cheapest = min(cells, key=lambda cell: cell["median_cost_r"]) if cells else None
    passing = [cell for cell in out["levels"].get("cell", [])
               if cell["pass"] and cell["trades"] >= MIN_CELL_TRADES]
    slots_passing = [cell for cell in out["levels"].get("slot", []) if cell["pass"]]
    under = [cell for cell in cells if cell["median_cost_r"] <= FAIL_COST_R]
    return {
        "cells_scored": len(cells),
        "cells_under_0.25R": len(under),
        "cells_reaching_1.33R": len([cell for cell in cells
                                     if (cell["median_mfe_r"] or 0) >= TARGET_R]),
        "cells_passing": len(passing),
        "slots_scored": len(slots),
        "slots_passing": len(slots_passing),
        "cheapest_cell": None if cheapest is None else {
            "instrument": cheapest["instrument"], "timeframe": cheapest["timeframe"],
            "utc_hour": cheapest["utc_hour"], "vol_bucket": cheapest["vol_bucket"],
            "median_cost_r": cheapest["median_cost_r"],
            "median_mfe_r": cheapest["median_mfe_r"],
            "target_rate": cheapest["target_rate"], "trades": cheapest["trades"],
            "cost_samples": cheapest["cost_samples"]},
        "pass": bool(passing or slots_passing),
        "fail_closes_directional": not under,
    }


def _row(cell: dict[str, Any]) -> str:
    hour = "" if cell.get("utc_hour") is None else f" {cell['utc_hour']:02d}h"
    bucket = "" if not cell.get("vol_bucket") else f"/{cell['vol_bucket']}"
    cost = "  n/a " if cell["median_cost_r"] is None else f"{cell['median_cost_r']:6.3f}"
    mfe = "  n/a " if cell["median_mfe_r"] is None else f"{cell['median_mfe_r']:6.2f}"
    net = "  n/a " if cell["net_r_per_trade"] is None else f"{cell['net_r_per_trade']:+6.3f}"
    return (f"{cell['instrument']:<8}{cell['timeframe']:>4}{hour}{bucket:<6}"
            f" {cost} {mfe} {cell['target_rate']:5.1%} {net} {cell['trades']:5d}"
            f" {cell['cost_samples']:4d} {cell['cost_basis']:<10}"
            f" {'PASS' if cell['pass'] else ''}")


HEADER = ("instrument  tf hour/bucket  cost/R  mfe/R  target    net/R trades"
          "  n_cost basis")


def table(cells: list[dict[str, Any]], limit: int = 20, *, order: str = "net") -> str:
    """The table, best first: a census nobody can read is a census nobody uses."""
    scored = [cell for cell in cells if cell["net_r_per_trade"] is not None
              and cell["trades"] >= MIN_CELL_TRADES]
    scored.sort(key=lambda cell: cell["net_r_per_trade"], reverse=(order != "worst"))
    lines = [HEADER]
    for cell in scored[:limit]:
        lines.append(_row(cell))
    return "\n".join(lines)


def holdout(cells: list[dict[str, Any]], later: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Re-score the cells that passed on a later window than the one that chose them.

    A cell that only works in the week it was found in was found by looking, which is what
    the deflation is for and what this second week tests directly. The same instrument, frame,
    hour and bucket are looked up in the later census and both numbers are returned side by
    side, including when the later window has nothing to say.
    """
    index = {(cell["instrument"], cell["timeframe"], cell["utc_hour"], cell["vol_bucket"]): cell
             for cell in later}
    rows = []
    for cell in cells:
        key = (cell["instrument"], cell["timeframe"], cell["utc_hour"], cell["vol_bucket"])
        match = index.get(key)
        rows.append({
            "instrument": cell["instrument"], "timeframe": cell["timeframe"],
            "utc_hour": cell["utc_hour"], "vol_bucket": cell["vol_bucket"],
            "discovery_cost_r": cell["median_cost_r"],
            "discovery_net_r": cell["net_r_per_trade"],
            "holdout_cost_r": None if match is None else match["median_cost_r"],
            "holdout_net_r": None if match is None else match["net_r_per_trade"],
            "holdout_trades": 0 if match is None else match["trades"],
            "holdout_cost_samples": 0 if match is None else match["cost_samples"],
            "held": bool(match is not None and match["median_cost_r"] is not None
                         and match["median_cost_r"] <= PASS_COST_R
                         and (match["median_mfe_r"] or 0) >= TARGET_R),
        })
    return rows


def main(argv: list[str] | None = None) -> int:
    """Print the census for the store this deployment holds."""
    args = list(sys.argv[1:] if argv is None else argv)
    path = None
    as_json = "--json" in args
    horizon = None
    holdout_from = None
    for index, arg in enumerate(args):
        if arg == "--path" and index + 1 < len(args):
            path = args[index + 1]
        if arg == "--horizon-days" and index + 1 < len(args):
            horizon = int(args[index + 1])
        if arg == "--holdout-from" and index + 1 < len(args):
            holdout_from = args[index + 1]
    target = __import__("pathlib").Path(path) if path else None
    store = cost_probe.feed_status(path=target)
    if "--sweep" in args:
        sweep = target_sweep(target)
        if as_json:
            print(json.dumps({**sweep, "store": store}, indent=1, default=str))
            return 0
        rows = [row for row in sweep["rows"] if row["trades"] >= MIN_SWEEP_TRADES]
        rows.sort(key=lambda row: row["net_r_per_trade"], reverse=True)
        print(f"store: {store['rows']} rows, {store['measured']} measured spreads;"
              f" {sweep['combinations']} combinations scored, {len(rows)} with enough trades")
        print("instrument  tf target  days  cost/R  hit    break-even  net/R   t     trades")
        for row in rows[:20]:
            print(f"{row['instrument']:<8}{row['timeframe']:>4} {row['target_r']:5.2f} {row['horizon_days']:5d}"
                  f" {row['median_cost_r']:7.3f} {row['target_rate']:5.1%} {row['breakeven_hit_rate']:8.1%}"
                  f" {row['net_r_per_trade']:+7.3f} {row['t_stat']:+5.2f} {row['trades']:5d}")
        positive = [row for row in rows if row["net_r_per_trade"] > 0]
        print(f"positive combinations: {len(positive)} of {len(rows)}")
        for row in positive[:10]:
            print("  ", row["instrument"], row["timeframe"], row["target_r"], row["horizon_days"],
                  row["net_r_per_trade"], row["t_stat"], row["trades"],
                  row.get("deflated", {}).get("verdict", ""))
        return 0
    result: dict[str, Any] = {"store": store}
    if holdout_from:
        cutoff = int(__import__("datetime").datetime.fromisoformat(
            holdout_from).timestamp())
        first = census(target, until=cutoff, horizon_days=horizon)
        second = census(target, since=cutoff, horizon_days=horizon)
        result["discovery"] = first
        result["holdout"] = second
        chosen = [cell for cell in first["levels"]["slot"] if cell["pass"]]
        result["holdout_check"] = holdout(chosen, second["levels"]["slot"])
        result["horizon_days"] = first.get("horizon_days")
    else:
        result = {"store": store, **census(target, horizon_days=horizon)}
    result["cost_stability"] = cost_stability(target)
    result["hour_profile"] = hour_profile(target)
    if as_json:
        print(json.dumps(result, indent=1, default=str))
        return 0
    print(f"store: {store['rows']} rows, {store['bars']} bars, {store['measured']} measured"
          f" spreads; horizon {result.get('horizon_days')} days")
    windows = [("discovery", result.get("discovery", {})), ("holdout", result.get("holdout", {}))]
    for label, window in windows:
        if window:
            print(f"\n#### {label} window: horizon {window.get('horizon_days')} days")
            print("verdict:", json.dumps(window.get("verdict", {}), default=str))
    for name in ("slot", "hour", "cell"):
        cells = result.get("levels", {}).get(name, [])
        if not cells:
            continue
        print(f"\n== {name} level ({len(cells)} scored) ==")
        print(table(cells, limit=15))
        print(table(cells, limit=5, order="worst"))
    verdict = result.get("verdict", {})
    print("\nverdict:", json.dumps(verdict, default=str))
    for row in result.get("holdout_check", []):
        print("holdout:", json.dumps(row, default=str))
    return 0



def cost_stability(path=None) -> list[dict[str, Any]]:
    """Whether a slot's spread held still between the first and second half of its readings.

    A census priced on six days of readings cannot be held out against a later week, because
    the later week does not exist yet. What it can do is split its own readings in time: a
    slot whose second-half median is a different number from its first-half median is a slot
    whose price has not settled, and the report says so rather than averaging the two into
    one confident figure.
    """
    rows = _cost_rows(path)
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault((row["instrument"], row["timeframe"]), []).append(row)
    out = []
    for (instrument, timeframe), readings in sorted(grouped.items()):
        ordered = sorted(readings, key=lambda row: int(row["sampled_at"] or 0))
        if len(ordered) < 4:
            continue
        half = len(ordered) // 2
        first = _median(row["cost_per_r"] for row in ordered[:half])
        second = _median(row["cost_per_r"] for row in ordered[half:])
        if first is None or second is None:
            continue
        out.append({"instrument": instrument, "timeframe": timeframe,
                    "readings": len(ordered),
                    "first_half_cost_r": first, "second_half_cost_r": second,
                    "ratio": round(second / first, 3) if first else None,
                    "first_at": int(ordered[0]["sampled_at"] or 0),
                    "last_at": int(ordered[-1]["sampled_at"] or 0)})
    return out


def hour_profile(path=None, *, horizon_days: int | None = None) -> list[dict[str, Any]]:
    """Cost and move by hour of the day, each reading taken relative to its own slot.

    Absolute cost per R cannot be compared across instruments - gold at 1h costs 0.01R and
    PLNJPY at 5m costs 15R, and averaging them answers nothing. So every reading is divided by
    the median of its own slot first, and the hour is then the median of those ratios: a value
    above 1 means that hour is more expensive than the instrument's usual, wherever the
    instrument sits on the absolute scale. The move side is normalised the same way, so the
    two columns answer "which hours are cheap" and "which hours actually move".
    """
    days = holding_horizon.horizon_days(horizon_days)
    horizon_seconds = int(days) * 86400
    costs = _cost_rows(path)
    slot_median: dict[tuple[str, str], float] = {}
    grouped: dict[tuple[str, str], list[float]] = {}
    for row in costs:
        grouped.setdefault((row["instrument"], row["timeframe"]), []).append(row["cost_per_r"])
    for key, values in grouped.items():
        median = _median(values)
        if median:
            slot_median[key] = median
    cost_ratios: dict[int, list[float]] = {}
    cost_counts: dict[int, int] = {}
    for row in costs:
        key = (row["instrument"], row["timeframe"])
        base = slot_median.get(key)
        if not base:
            continue
        hour = int(row["utc_hour"])
        cost_ratios.setdefault(hour, []).append(float(row["cost_per_r"]) / base)
        cost_counts[hour] = cost_counts.get(hour, 0) + 1
    move_ratios: dict[int, list[float]] = {}
    for (instrument, timeframe), series in _bars_by_slot(path).items():
        if timeframe not in ("1m", "5m", "15m", "1h", "4h"):
            continue
        entries = _entry_rows(series, timeframe, horizon_seconds=horizon_seconds)
        if not entries:
            continue
        base = _median(entry["mfe_r"] for entry in entries)
        if not base:
            continue
        for entry in entries:
            move_ratios.setdefault(entry["utc_hour"], []).append(entry["mfe_r"] / base)
    out = []
    for hour in range(24):
        out.append({
            "utc_hour": hour,
            "cost_readings": cost_counts.get(hour, 0),
            "cost_vs_slot_median": _median(cost_ratios.get(hour, [])),
            "trades": len(move_ratios.get(hour, [])),
            "move_vs_slot_median": _median(move_ratios.get(hour, [])),
        })
    return out


# The grid the nearer-target question is asked over. It is written down before the answer is
# looked at, and every combination in it counts as a trial when the result is deflated: a
# sweep that only counts its winners is a sweep that finds edges in noise.
TARGET_GRID = (0.5, 0.75, 1.0, 1.25, 1.33, 1.5, 2.0)
HORIZON_GRID = (1, 2, 3, 5, 10)
MIN_SWEEP_TRADES = 30


def _walk(bars: list[dict[str, Any]], index: int, stop_pct: float,
          targets: Iterable[float], horizon_seconds: int) -> dict[str, Any]:
    """One forward pass per entry, so every target and horizon is read off the same path.

    Walking the bars once per target would answer the same question seven times and cost seven
    times as much; the path is the same, only the threshold and the deadline move. The pass
    stops at the last deadline, so nothing beyond the longest horizon is read.
    """
    entry = bars[index]["close"]
    stop = entry * stop_pct / 100.0
    deadline = bars[index]["bar_ts"] + int(horizon_seconds)
    out: dict[str, Any] = {"bar_ts": bars[index]["bar_ts"], "entry": entry,
                           "stop_pct": stop_pct, "sides": {}}
    for side, sign in (("long", 1.0), ("short", -1.0)):
        stop_index = None
        hits: dict[float, int | None] = {float(target): None for target in targets}
        best = 0.0
        closes: list[tuple[int, float]] = []
        for position in range(index + 1, len(bars)):
            bar = bars[position]
            if bar["bar_ts"] > deadline:
                break
            favourable = (bar["high"] - entry) if sign > 0 else (entry - bar["low"])
            adverse = (entry - bar["low"]) if sign > 0 else (bar["high"] - entry)
            best = max(best, favourable)
            if stop_index is None and adverse >= stop:
                stop_index = position
            for target in hits:
                if hits[target] is None and favourable >= stop * target:
                    hits[target] = position
            closes.append((bar["bar_ts"], bar["close"]))
        out["sides"][side] = {"stop_index": stop_index, "hits": hits, "closes": closes,
                              "mfe_r": best / stop if stop else 0.0}
    return out


def _sweep_result(walk: dict[str, Any], bars: list[dict[str, Any]], index: int,
                  target: float, horizon_seconds: int, side: str) -> tuple[float, bool]:
    """The trade's result in R and whether the target ended it, for one side."""
    sign = 1.0 if side == "long" else -1.0
    entry = walk["entry"]
    stop = entry * walk["stop_pct"] / 100.0
    deadline = bars[index]["bar_ts"] + int(horizon_seconds)
    state = walk["sides"][side]
    hit, stop_index = state["hits"][float(target)], state["stop_index"]

    def at(position: int) -> int:
        return bars[position]["bar_ts"]

    if hit is not None and at(hit) <= deadline and (stop_index is None or hit < stop_index):
        return float(target), True
    if stop_index is not None and at(stop_index) <= deadline:
        return -1.0, False
    closes = [item for item in state["closes"] if item[0] <= deadline]
    if not closes:
        return 0.0, False
    return sign * (closes[-1][1] - entry) / stop, False


def target_sweep(path=None, *, targets: Iterable[float] = TARGET_GRID,
                 horizons: Iterable[int] = HORIZON_GRID, max_cost_r: float = 0.25,
                 since: int | None = None, until: int | None = None,
                 min_trades: int = MIN_SWEEP_TRADES) -> dict[str, Any]:
    """Every target against every holding horizon, in the cells whose cost can pay for them.

    Two exits are scored. A time exit closes whatever is open at the horizon and banks its
    own result, which is what the system does today. A resolved exit waits for the target or
    the stop and never times out, which is the question "is the horizon cutting the move
    short" - and its trade count is smaller, because a trade that never resolves before the
    data ends is not evidence either way.
    """
    targets = tuple(float(target) for target in targets)
    horizons = tuple(int(days) for days in horizons)
    costs = _cost_rows(path)
    slot_cost: dict[tuple[str, str], tuple[float, int]] = {}
    grouped: dict[tuple[str, str], list[float]] = {}
    for row in costs:
        grouped.setdefault((row["instrument"], row["timeframe"]), []).append(row["cost_per_r"])
    for key, values in grouped.items():
        median = _median(values)
        if median is not None:
            slot_cost[key] = (median, len(values))
    rows: list[dict[str, Any]] = []
    for (instrument, timeframe), series in sorted(_bars_by_slot(path).items()):
        if timeframe not in ("1m", "5m", "15m", "1h", "4h"):
            continue
        price = slot_cost.get((instrument, timeframe))
        if price is None or price[0] > max_cost_r or price[1] < MIN_CELL_COST_SAMPLES:
            continue
        last_ts = series[-1]["bar_ts"]
        # One set of entries per horizon, not one set for the longest horizon. A ten-day
        # horizon reaches back further than the data does, so sharing its entries would score
        # every shorter horizon on the oldest slice of the series only - a different period,
        # and a different answer, wearing the same label.
        for days in horizons:
            seconds = days * 86400
            entries = []
            for index in range(len(series)):
                bar_ts = series[index]["bar_ts"]
                if since is not None and bar_ts < since:
                    continue
                if until is not None and bar_ts >= until:
                    continue
                if bar_ts + seconds > last_ts:
                    continue
                stop_pct = atr_pct(series, index)
                if stop_pct is None:
                    continue
                entries.append((index, _walk(series, index, stop_pct, targets, seconds)))
            if len(entries) < min_trades:
                continue
            for target in targets:
                series_r, wins = [], 0.0
                for index, walk in entries:
                    total = 0.0
                    for side in ("long", "short"):
                        value, ended = _sweep_result(walk, series, index, target, seconds, side)
                        total += value
                        wins += 1.0 if ended else 0.0
                    series_r.append(total / 2.0 - price[0])
                n = len(series_r)
                mean = sum(series_r) / n
                sd = (sum((value - mean) ** 2 for value in series_r) / (n - 1)) ** 0.5 if n > 1 else 0.0
                rows.append({
                    "instrument": instrument, "timeframe": timeframe,
                    "target_r": target, "horizon_days": days,
                    "median_cost_r": round(price[0], 6), "cost_samples": price[1],
                    "trades": n, "target_rate": round(wins / (2.0 * n), 4),
                    "breakeven_hit_rate": round(_breakeven_hit_rate(price[0], target), 4),
                    "net_r_per_trade": round(mean, 6),
                    "t_stat": round(mean / (sd / math.sqrt(n)), 3) if sd > 0 and n > 1 else 0.0,
                    "_series": series_r,
                })
    out = {"targets": list(targets), "horizons": horizons, "max_cost_r": max_cost_r,
           "combinations": len(rows), "rows": rows}
    _deflate_rows(out)
    return out


def _deflate_rows(out: dict[str, Any]) -> None:
    """Deflate every combination against the number of combinations the sweep scored."""
    rows = out["rows"]
    sharpes = []
    for row in rows:
        sr, _, _ = _sharpe(row["_series"])
        sharpes.append(sr)
    sane = [value for value in sharpes if math.isfinite(value) and abs(value) <= 5.0]
    variance = statistics.pvariance(sane) if len(sane) > 1 else 1.0
    variance = min(variance, 4.0)
    trials = max(1, len(rows))
    for row in rows:
        sr, skew, kurt = _sharpe(row["_series"])
        row["sharpe"] = round(sr, 4)
        if row["net_r_per_trade"] > 0 and row["trades"] >= MIN_SWEEP_TRADES and trials > 1:
            try:
                row["deflated"] = deflated_sharpe.deflated_sharpe(
                    sr, len(row["_series"]), trials=trials, trial_sr_variance=variance or 1.0,
                    skew=skew, kurtosis=kurt)
            except ValueError:
                row["deflated"] = {"verdict": "not_deflatable"}


if __name__ == "__main__":
    raise SystemExit(main())
