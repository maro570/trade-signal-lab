"""Walk-forward ridge on the frozen features, and the two measurements that decide it.

The specification is `docs/OWN_MODEL_PREREGISTRATION.md`, committed before this ran: the
feature list, the frames, the horizons, the fold sizes, `alpha = 10.0`, the cost basis and
the pass bar all come from there. Nothing here searches, tunes or re-runs. One alpha, one
window size, one block size, one result.

What it computes:

* A ridge model per (frame, horizon), pooled across the five instruments, refit on every
  fold. The target is the forward return in units of the entry bar's own ATR, which is what
  makes one pooled model meaningful across EURUSD and gold.
* Strictly walk-forward folds with a purge: the last `horizon` rows of each training window
  are dropped, so no training target reaches past the first predicted bar.
* IC - Spearman rank correlation between prediction and the realised forward return, per
  instrument and per horizon, on non-overlapping samples, with a Fisher-z 95% interval.
  Reuses `research/forecast_ic.py` so there is one implementation of the statistic.
* Net R at 3 days, after the project's own measured spread, in the same R the app sizes
  positions in (1.5 x ATR).
* The two naive baselines beside every number: predict zero, and predict the sign of the
  last return.

Usage:
  python3 research/own_model_walkforward.py --data /tmp/tsl --out /tmp/tsl/own_model_result.json
"""
from __future__ import annotations

import argparse
import datetime
import json
import math
import os
import sys

import bisect

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))

from backend.all_in_cost import cost_per_r, describe_all_in  # noqa: E402
from research import own_model_data as data  # noqa: E402
from research.forecast_ic import information_coefficient  # noqa: E402

INSTRUMENTS = ("EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "XAUUSD")
FRAME_HORIZONS = {"1h": (1,), "1d": (1, 3)}
TRAIN_SIZE = {"1h": 8000, "1d": 1500}
# The fold calendar is one instrument's own bars, not the union of all five: the daily feeds
# stamp gold at New York midnight and AUDUSD an hour off the other pairs, so a union axis
# would make "1,500 bars" mean about 800 real days. The reference is the instrument with the
# longest history on that frame, so every other instrument's rows fall inside it.
REFERENCE = {"1h": "EURUSD", "1d": "USDJPY"}
BLOCK_SIZE = {"1h": 1000, "1d": 250}
ALPHA = 10.0
STOP_ATR = 1.5
ATR_PERIOD = 14
# The project's own measured broker spread, per instrument, in percent of price
# (docs/HORIZON_ALLIN_COST_STUDY_RESULT.md section 1). Gold is the futures proxy the study
# also used. Nothing here is re-estimated.
SPREAD_PCT = {"EURUSD": 0.00485, "GBPUSD": 0.00483, "USDJPY": 0.00803,
              "AUDUSD": 0.01468, "XAUUSD": 0.00648}
Z95 = 1.959964
WEEK_SECONDS = 7 * 24 * 3600
BOOTSTRAP_REPS = 1000
BOOTSTRAP_SEED = 42
# The 1h cost per R the project measured on the broker's own feed
# (docs/MOMENTUM_1H_RESULT.md, tabulated in docs/HORIZON_ALLIN_COST_STUDY_RESULT.md).
MEASURED_1H_COST_PER_R = {"EURUSD": 0.0310, "GBPUSD": 0.0300, "USDJPY": 0.0344,
                          "AUDUSD": 0.0655, "XAUUSD": 0.0101}


def iso(stamp):
    return datetime.datetime.fromtimestamp(stamp, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M")


def load_frame(directory, frame):
    """Every instrument's feature rows for one frame, cross-sectionals included."""
    bars = {}
    rows = {}
    for instrument in INSTRUMENTS:
        series = data.load_bars(directory, instrument, frame)
        if len(series) < 2:
            raise SystemExit(f"no bars for {instrument} {frame}: run --fetch first")
        # The feed's last bar can be the bar still forming (it is stamped mid-session and
        # carries o=h=l=c), and an exit price must not be a forming bar. One bar is dropped
        # from the end of every series, before any feature or target is built.
        bars[instrument] = series[:-1]
        rows[instrument] = data.build_rows(bars[instrument], frame)
    data.add_cross_sectional(rows)
    return bars, rows


def fold_schedule(axis, train_size, block, horizon):
    """Contiguous walk-forward folds over the shared time axis, with a purge at the seam."""
    folds = []
    position = 0
    while position + train_size + block <= len(axis):
        folds.append({"train_from": axis[position], "train_to": axis[position + train_size - 1],
                      "predict_from": axis[position + train_size],
                      "predict_to": axis[position + train_size + block - 1],
                      "train_lo": position, "train_hi": position + train_size - horizon,
                      "predict_lo": position + train_size,
                      "predict_hi": position + train_size + block})
        position += block
    return folds


def fit_ridge(matrix, target, alpha=ALPHA):
    """Closed-form ridge on standardised columns. Returns what prediction needs."""
    mean_x = matrix.mean(axis=0)
    scale = matrix.std(axis=0)
    scale[scale == 0] = 1.0
    standardised = (matrix - mean_x) / scale
    mean_y = float(target.mean())
    centred = target - mean_y
    gram = standardised.T @ standardised + alpha * np.eye(standardised.shape[1])
    coefficients = np.linalg.solve(gram, standardised.T @ centred)
    return {"mean_x": mean_x, "scale": scale, "mean_y": mean_y, "coefficients": coefficients}


def predict(model, matrix):
    standardised = (matrix - model["mean_x"]) / model["scale"]
    return model["mean_y"] + standardised @ model["coefficients"]


def run_frame(bars, rows, frame, horizon, feature_names):
    """Fit and predict every fold for one (frame, horizon); return the predictions."""
    axis = sorted({row["t"] for row in rows[REFERENCE[frame]]})

    def index_of(stamp):
        return bisect.bisect_right(axis, stamp) - 1
    folds = fold_schedule(axis, TRAIN_SIZE[frame], BLOCK_SIZE[frame], horizon)
    predictions = []
    fold_rows = []
    coefficient_sum = np.zeros(len(feature_names))
    for fold_number, fold in enumerate(folds, start=1):
        train_matrix = []
        train_target = []
        predict_matrix = []
        predict_rows = []
        for instrument, series in rows.items():
            for row in series:
                position = index_of(row["t"])
                values = [row["features"][name] for name in feature_names]
                if fold["train_lo"] <= position < fold["train_hi"]:
                    train_matrix.append(values)
                    train_target.append(row["y"])
                elif fold["predict_lo"] <= position < fold["predict_hi"]:
                    predict_matrix.append(values)
                    predict_rows.append((instrument, row))
        if not train_matrix or not predict_matrix:
            continue
        model = fit_ridge(np.asarray(train_matrix, dtype=float),
                          np.asarray(train_target, dtype=float))
        coefficient_sum += model["coefficients"]
        outputs = predict(model, np.asarray(predict_matrix, dtype=float))
        for (instrument, row), output in zip(predict_rows, outputs):
            predictions.append({"symbol": instrument, "t": row["t"], "prediction": float(output),
                                "fwd_ret": row["fwd_ret"], "y": row["y"],
                                "close": row["close"], "atr14_pct": row["features"]["atr14_pct"],
                                "ret_1": row["ret_1"], "fold": fold_number})
        fold_rows.append({"fold": fold_number,
                          "train": f"{iso(fold['train_from'])} -> {iso(fold['train_to'])}",
                          "predict": f"{iso(fold['predict_from'])} -> {iso(fold['predict_to'])}",
                          "train_rows": len(train_matrix), "predict_rows": len(predict_rows)})
    return {"predictions": predictions, "folds": fold_rows,
            "mean_coefficients": (coefficient_sum / max(len(fold_rows), 1)).tolist()}


def stride_sample(predictions, horizon):
    """Non-overlapping samples only: every `horizon`-th prediction of each instrument."""
    by_symbol = {}
    for row in predictions:
        by_symbol.setdefault(row["symbol"], []).append(row)
    out = {}
    for symbol, series in by_symbol.items():
        series.sort(key=lambda row: row["t"])
        out[symbol] = series[::horizon]
    return out


def _ranks(values):
    """Average ranks, so ties (a sign baseline has three values) do not depend on order."""
    order = np.argsort(values, kind="mergesort")
    ordered = values[order]
    unique, inverse, counts = np.unique(ordered, return_inverse=True, return_counts=True)
    ends = np.cumsum(counts)
    starts = ends - counts
    average = (starts + ends + 1) / 2.0
    ranks = np.empty(len(values), dtype=float)
    ranks[order] = average[inverse]
    return ranks


def _spearman(values_x, values_y):
    rank_x, rank_y = _ranks(values_x), _ranks(values_y)
    if rank_x.std() == 0 or rank_y.std() == 0:
        return None
    return float(np.corrcoef(rank_x, rank_y)[0, 1])


def _cluster_draw(weeks, rng):
    """Row indices for one week-clustered bootstrap draw.

    Origins in the same week are not independent, so the week is the resampling unit and a
    drawn week brings all of its rows with it. `np.repeat` keeps this O(rows) per draw.
    """
    unique, inverse = np.unique(weeks, return_inverse=True)
    drawn = rng.integers(0, len(unique), size=len(unique))
    multiplicity = np.bincount(drawn, minlength=len(unique))[inverse]
    return np.repeat(np.arange(len(weeks)), multiplicity)


def clustered_mean(values, weeks, reps=BOOTSTRAP_REPS, seed=BOOTSTRAP_SEED):
    """Mean of `values` with a 95% interval from a week-clustered bootstrap."""
    if len(values) < 2:
        return {"n": int(len(values)), "mean": (float(values[0]) if len(values) else None),
                "ci_low": None, "ci_high": None}
    rng = np.random.default_rng(seed)
    draws = []
    for _ in range(reps):
        index = _cluster_draw(weeks, rng)
        if len(index) > 1:
            draws.append(float(values[index].mean()))
    draws.sort()
    return {"n": int(len(values)), "mean": round(float(values.mean()), 6),
            "ci_low": round(draws[int(0.025 * (len(draws) - 1))], 6) if draws else None,
            "ci_high": round(draws[int(0.975 * (len(draws) - 1))], 6) if draws else None,
            "weeks": int(len(np.unique(weeks))), "reps": len(draws),
            "basis": "week_clustered_bootstrap"}


def ic_delta_vs_sign_last(sampled, reps=BOOTSTRAP_REPS, seed=BOOTSTRAP_SEED):
    """Model IC minus the sign-of-last-return baseline IC, on identical origins.

    Paired, and clustered by week for the same reason the swap kit's benchmark is: an hour is
    not independent of the hour before it, and a plain interval would report a precision the
    data does not have.
    """
    predictions, baseline, realised, weeks = [], [], [], []
    for symbol, series in sorted(sampled.items()):
        for row in series:
            predictions.append(row["prediction"])
            baseline.append(1.0 if row["ret_1"] > 0 else (-1.0 if row["ret_1"] < 0 else 0.0))
            realised.append(row["fwd_ret"])
            weeks.append(row["t"] // WEEK_SECONDS)
    predictions = np.asarray(predictions, dtype=float)
    baseline = np.asarray(baseline, dtype=float)
    realised = np.asarray(realised, dtype=float)
    weeks = np.asarray(weeks, dtype=np.int64)
    model_ic = _spearman(predictions, realised)
    baseline_ic = _spearman(baseline, realised)
    if model_ic is None or baseline_ic is None:
        return {"status": "degenerate_series", "n": int(len(predictions))}
    rng = np.random.default_rng(seed)
    draws = []
    for _ in range(reps):
        index = _cluster_draw(weeks, rng)
        if len(index) < 30:
            continue
        model_draw = _spearman(predictions[index], realised[index])
        baseline_draw = _spearman(baseline[index], realised[index])
        if model_draw is not None and baseline_draw is not None:
            draws.append(model_draw - baseline_draw)
    draws.sort()
    return {"n": int(len(predictions)), "weeks": int(len(np.unique(weeks))),
            "model_ic": round(model_ic, 5), "baseline_ic": round(baseline_ic, 5),
            "delta": round(model_ic - baseline_ic, 5),
            "ci_low": round(draws[int(0.025 * (len(draws) - 1))], 5) if draws else None,
            "ci_high": round(draws[int(0.975 * (len(draws) - 1))], 5) if draws else None,
            "reps": len(draws), "basis": "paired_week_clustered_bootstrap"}


def mean_interval(values, z=Z95):
    if len(values) < 2:
        return {"n": len(values), "mean": (values[0] if values else None),
                "ci_low": None, "ci_high": None}
    mean = sum(values) / len(values)
    variance = sum((value - mean) ** 2 for value in values) / (len(values) - 1)
    half = z * math.sqrt(variance / len(values))
    return {"n": len(values), "mean": round(mean, 6), "ci_low": round(mean - half, 6),
            "ci_high": round(mean + half, 6),
            "t": round(mean / (math.sqrt(variance / len(values))), 3) if variance > 0 else None}


def ic_panel(sampled, minimum_samples=30):
    """The IC table: per instrument, plus a pooled row, for the model and both baselines."""
    table = {}
    pooled = {"model": [], "sign_last": [], "zero": []}
    for symbol, series in sorted(sampled.items()):
        model_pairs = [(row["prediction"], row["fwd_ret"]) for row in series]
        sign_pairs = [(1.0 if row["ret_1"] > 0 else (-1.0 if row["ret_1"] < 0 else 0.0),
                       row["fwd_ret"]) for row in series]
        normalised = [(row["prediction"], row["y"]) for row in series]
        table[symbol] = {
            "model": information_coefficient(model_pairs, minimum_samples),
            "model_vs_risk_normalised": information_coefficient(normalised, minimum_samples),
            "sign_last": information_coefficient(sign_pairs, minimum_samples),
            "zero": {"n": len(model_pairs), "ic": None, "ci_low": None, "ci_high": None,
                     "hit_rate": None, "status": "constant_prediction_no_information"},
        }
        pooled["model"].extend(model_pairs)
        pooled["sign_last"].extend(sign_pairs)
    pooled_table = {
        "model": information_coefficient(pooled["model"], minimum_samples),
        "sign_last": information_coefficient(pooled["sign_last"], minimum_samples),
        "zero": {"n": len(pooled["model"]), "ic": None, "ci_low": None, "ci_high": None,
                 "hit_rate": None, "status": "constant_prediction_no_information"},
    }
    return {"by_instrument": table, "pooled": pooled_table}


def net_r_panel(bars, sampled, horizon):
    """Net R after the project's own measured spread, on the same non-overlapping sample."""
    panels = {}
    pooled = {"model": [], "sign_last": [], "weeks": []}
    for symbol, series in sorted(sampled.items()):
        series_bars = bars[symbol]
        position_of = {bar["t"]: position for position, bar in enumerate(series_bars)}
        blocks = data.three_day_frame(series_bars)
        atr_blocks = data.wilder_atr(blocks, ATR_PERIOD)
        model_r, sign_r, skipped = [], [], 0
        for row in series:
            index = position_of.get(row["t"])
            block = index // 3 - 1 if index is not None else None
            if block is None or block < ATR_PERIOD - 1 or block >= len(atr_blocks):
                skipped += 1
                continue
            atr3 = atr_blocks[block]
            if not atr3 or atr3 <= 0:
                skipped += 1
                continue
            entry, exit_close = row["close"], None
            future = index + horizon
            if future >= len(series_bars):
                skipped += 1
                continue
            exit_close = series_bars[future]["c"]
            stop = STOP_ATR * atr3
            for label, direction, bucket in (
                    ("model", 1.0 if row["prediction"] > 0 else (-1.0 if row["prediction"] < 0 else 0.0), model_r),
                    ("sign_last", 1.0 if row["ret_1"] > 0 else (-1.0 if row["ret_1"] < 0 else 0.0), sign_r)):
                if direction == 0:
                    continue
                # The project's own arithmetic, from backend/all_in_cost.py: the cost as a
                # fraction of the risk the trade is taking, priced against the stop it would
                # actually place. Only the spread is observable before a trade exists; the
                # other components are named as missing rather than zeroed.
                stop_price = entry - stop if direction > 0 else entry + stop
                cost = cost_per_r(SPREAD_PCT[symbol], entry, stop_price)
                if cost is None:
                    continue
                gross = direction * (exit_close - entry) / stop
                bucket.append({"gross_r": gross, "cost_r": cost, "net_r": gross - cost,
                               "t": row["t"]})
        cost_basis = describe_all_in(spread_pct=SPREAD_PCT[symbol])
        panels[symbol] = {
            "model": {**mean_interval([row["net_r"] for row in model_r]),
                      "gross_r": mean_interval([row["gross_r"] for row in model_r]),
                      "cost_r": mean_interval([row["cost_r"] for row in model_r]),
                      "clustered": clustered_mean(
                          np.asarray([row["net_r"] for row in model_r]),
                          np.asarray([row["t"] // WEEK_SECONDS for row in model_r])) if model_r else None,
                      "cost_basis": cost_basis},
            "sign_last": {**mean_interval([row["net_r"] for row in sign_r]),
                          "gross_r": mean_interval([row["gross_r"] for row in sign_r]),
                          "cost_r": mean_interval([row["cost_r"] for row in sign_r])},
            "zero": {"n": len(model_r), "mean": 0.0, "note": "no position is taken"},
            "skipped": skipped,
        }
        pooled["model"].extend(row["net_r"] for row in model_r)
        pooled["sign_last"].extend(row["net_r"] for row in sign_r)
        pooled["weeks"].extend(row["t"] // WEEK_SECONDS for row in model_r)
    return {"by_instrument": panels,
            "pooled": {"model": mean_interval(pooled["model"]),
                       "model_clustered": clustered_mean(
                           np.asarray(pooled["model"]), np.asarray(pooled["weeks"]))
                       if pooled["model"] else None,
                       "sign_last": mean_interval(pooled["sign_last"]),
                       "zero": {"mean": 0.0, "note": "no position is taken"},
                       "cost_basis": describe_all_in(spread_pct=max(SPREAD_PCT.values())),
                       "cost_basis_note": "per-instrument spread; the pooled row shows the "
                                          "widest spread in the set as its basis"}}


def diagnostic_panel(bars, sampled, horizon):
    """Post-hoc, and labelled as such: where does the measured information live?

    The registered measurement enters at the close of the decision bar. This panel splits
    the same prediction into the move from that close to the next bar's open (the gap) and
    the move from that open to the exit (the part a trader can actually take), and repeats
    the IC and the net R with the entry at the next bar's open. It was added after the
    registered numbers existed, because a 0.56 IC on a currency pair is not credible and
    had to be located before it could be believed.
    """
    panels = {}
    pooled = {"gap": [], "session": [], "entry_open": []}
    for symbol, series in sorted(sampled.items()):
        series_bars = bars[symbol]
        position_of = {bar["t"]: position for position, bar in enumerate(series_bars)}
        blocks = data.three_day_frame(series_bars)
        atr_blocks = data.wilder_atr(blocks, ATR_PERIOD)
        gap_pairs, session_pairs, open_pairs = [], [], []
        net_r = []
        outside = 0
        gaps = []
        for row in series:
            index = position_of.get(row["t"])
            if index is None or index + horizon >= len(series_bars):
                continue
            entry_next = series_bars[index + 1]["o"]
            exit_close = series_bars[index + horizon]["c"]
            gap = math.log(entry_next / row["close"])
            session = math.log(exit_close / entry_next)
            gap_pairs.append((row["prediction"], gap))
            session_pairs.append((row["prediction"], session))
            open_pairs.append((row["prediction"], session))
            gaps.append(abs(gap))
            if entry_next > series_bars[index]["h"] or entry_next < series_bars[index]["l"]:
                outside += 1
            block = index // 3 - 1
            if horizon == 3 and ATR_PERIOD - 1 <= block < len(atr_blocks) and atr_blocks[block]:
                atr3 = atr_blocks[block]
                direction = 1.0 if row["prediction"] > 0 else (-1.0 if row["prediction"] < 0 else 0.0)
                if direction:
                    stop_price = entry_next - STOP_ATR * atr3 if direction > 0 else entry_next + STOP_ATR * atr3
                    cost = cost_per_r(SPREAD_PCT[symbol], entry_next, stop_price)
                    if cost is not None:
                        net_r.append(direction * (exit_close - entry_next) / (STOP_ATR * atr3) - cost)
        panels[symbol] = {
            "n": len(gap_pairs),
            "ic_vs_gap": information_coefficient(gap_pairs, 30),
            "ic_vs_session": information_coefficient(session_pairs, 30),
            "mean_abs_gap_bp": round(sum(gaps) / len(gaps) * 10000, 2) if gaps else None,
            "next_open_outside_prior_range_pct": round(outside / len(gap_pairs) * 100, 1) if gap_pairs else None,
            "net_r_entry_next_open": mean_interval(net_r) if net_r else {"n": 0},
        }
        pooled["gap"].extend(gap_pairs)
        pooled["session"].extend(session_pairs)
        pooled["entry_open"].extend(net_r)
    return {"by_instrument": panels,
            "pooled": {"ic_vs_gap": information_coefficient(pooled["gap"], 30),
                       "ic_vs_session": information_coefficient(pooled["session"], 30),
                       "net_r_entry_next_open": mean_interval(pooled["entry_open"])}}


def hourly_edge_arithmetic(bars, sampled):
    """Does the measured 1h information clear the measured 1h cost? Arithmetic, not a backtest.

    For a trade in the direction of the prediction, the expected return in R is about
    IC x sd(return in R), with the stop at 1.5 x ATR14 as the app sizes it. That is an upper
    bound on what a sign rule captures, and it is compared with the project's own measured
    cost per R at this horizon. It says whether a measured IC is anywhere near the cost, not
    what a strategy would earn.
    """
    out = {}
    for symbol, series in sorted(sampled.items()):
        series_bars = bars[symbol]
        position_of = {bar["t"]: position for position, bar in enumerate(series_bars)}
        returns_r = []
        for row in series:
            index = position_of.get(row["t"])
            if index is None or index + 1 >= len(series_bars):
                continue
            stop = STOP_ATR * row["atr14_pct"] * row["close"]
            returns_r.append((series_bars[index + 1]["c"] - row["close"]) / stop)
        if len(returns_r) < 3:
            continue
        mean = sum(returns_r) / len(returns_r)
        sd = math.sqrt(sum((value - mean) ** 2 for value in returns_r) / (len(returns_r) - 1))
        out[symbol] = {"n": len(returns_r), "sd_return_r": round(sd, 4)}
    return out


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default="/tmp/tsl")
    parser.add_argument("--out", default="/tmp/tsl/own_model_result.json")
    args = parser.parse_args(argv)

    result = {"alpha": ALPHA, "train_size": TRAIN_SIZE, "block_size": BLOCK_SIZE,
              "instruments": list(INSTRUMENTS), "spread_pct": SPREAD_PCT,
              "stop_atr": STOP_ATR, "frames": {}}
    for frame, horizons in FRAME_HORIZONS.items():
        bars, rows = load_frame(args.data, frame)
        feature_names = data.frame_features(frame)
        result["frames"][frame] = {"features": list(feature_names),
                                   "row_counts": {symbol: len(series) for symbol, series in rows.items()}}
        for horizon in horizons:
            with_targets = {symbol: data.add_targets(series, horizon)
                            for symbol, series in rows.items()}
            run = run_frame(bars, with_targets, frame, horizon, feature_names)
            sampled = stride_sample(run["predictions"], horizon)
            key = f"{frame}_h{horizon}"
            result["frames"][frame][key] = {
                "horizon_bars": horizon,
                "folds": run["folds"],
                "fold_count": len(run["folds"]),
                "prediction_count": len(run["predictions"]),
                "sample_count": sum(len(series) for series in sampled.values()),
                "ic": ic_panel(sampled),
                "mean_coefficients": dict(zip(feature_names, run["mean_coefficients"])),
                "prediction_sd": round(float(np.std([row["prediction"] for row in run["predictions"]])), 6),
                "ic_delta_vs_sign_last": ic_delta_vs_sign_last(sampled),
            }
            if horizon == 3:
                result["frames"][frame][key]["net_r"] = net_r_panel(bars, sampled, horizon)
            result["frames"][frame][key]["diagnostic_entry_next_open"] = diagnostic_panel(
                bars, sampled, horizon)
            if frame == "1h":
                arithmetic = hourly_edge_arithmetic(bars, sampled)
                for symbol, cell in arithmetic.items():
                    ic = result["frames"][frame][key]["diagnostic_entry_next_open"][
                        "by_instrument"][symbol]["ic_vs_session"]["ic"]
                    cell["ic_session"] = ic
                    cell["expected_r_per_trade"] = (round(ic * cell["sd_return_r"], 5)
                                                    if ic is not None else None)
                    cell["measured_cost_per_r_1h"] = MEASURED_1H_COST_PER_R[symbol]
                    cell["break_even_ic"] = (round(MEASURED_1H_COST_PER_R[symbol] / cell["sd_return_r"], 4)
                                             if cell["sd_return_r"] else None)
                result["frames"][frame][key]["hourly_edge_arithmetic"] = arithmetic
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, sort_keys=True)
    print("wrote", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
