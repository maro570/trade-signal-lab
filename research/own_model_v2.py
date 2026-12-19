"""The second design: the borrowed properties, built in numpy, measured the same way.

Everything here is fixed by `docs/OWN_MODEL_V2_PREREGISTRATION.md`, committed before this
file ran: 36 inputs, two heads (a ranking head fitted to within-fold ranks and a quantile
head fitted with the pinball loss), the frames, the folds, `alpha = 10.0`, the pass bar.

Two frames. The hourly frame is the provider's own hourly bars, which the first design showed
to be internally consistent. The aggregated daily frame is built from that same hourly series
by UTC date, because the provider's own daily FX bars are not a day's trading - their high and
low span the day while their open and close sit at its start.

The design is allowed to fail. Nothing in this file chooses a parameter from a score: the
feature list, the iteration count, the step schedule and the penalty are the ones the
pre-registration fixed.

Usage:
  python3 research/own_model_v2.py --data /tmp/tsl --out /tmp/tsl/own_model_v2_result.json \
      [--v1 /tmp/tsl/own_model_result.json]
"""
from __future__ import annotations

import argparse
import bisect
import datetime
import json
import math
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from backend.all_in_cost import cost_per_r, describe_all_in  # noqa: E402
from research import own_model_data as data  # noqa: E402
from research.forecast_ic import information_coefficient  # noqa: E402

# The model's name, asked for and given by the owner on 2026-12-20: ميزان (Mizan, "the
# scale"). `mizan` is the identifier used in code and result files.
MODEL_ID = "mizan"
MODEL_DISPLAY_NAME = "ميزان"
INSTRUMENTS = ("EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "XAUUSD")
FRAME_HOURLY = "1h"
FRAME_DAILY = "1d_agg"
FRAME_HORIZONS = {FRAME_HOURLY: (1,), FRAME_DAILY: (1, 3)}
TRAIN_SIZE = {FRAME_HOURLY: 8000, FRAME_DAILY: 250}
BLOCK_SIZE = {FRAME_HOURLY: 1000, FRAME_DAILY: 50}
REFERENCE = {FRAME_HOURLY: "EURUSD", FRAME_DAILY: "USDJPY"}
ALPHA = 10.0
QUANTILES = (0.10, 0.50, 0.90)
QUANTILE_ITERATIONS = 600
QUANTILE_STEP = 0.5
STOP_ATR = 1.5
ATR_PERIOD = 14
LONG_LOOKBACK = 250
SMA_SHORT, SMA_LONG, SMA_EXTRA = 20, 100, 250
ATR_PERCENTILE_WINDOW = 250
XS_CORR_WINDOW = 60
WEEK_SECONDS = 7 * 24 * 3600
BOOTSTRAP_REPS = 1000
BOOTSTRAP_SEED = 42
SPREAD_PCT = {"EURUSD": 0.00485, "GBPUSD": 0.00483, "USDJPY": 0.00803,
              "AUDUSD": 0.01468, "XAUUSD": 0.00648}
MEASURED_1H_COST_PER_R = {"EURUSD": 0.0310, "GBPUSD": 0.0300, "USDJPY": 0.0344,
                          "AUDUSD": 0.0655, "XAUUSD": 0.0101}
OWN_FEATURES = ("ret_1", "ret_5", "ret_20", "vol_20", "vol_100", "atr14_pct", "range_atr",
                "body_atr", "close_location", "dist_sma20", "dist_sma100",
                "atr_percentile_250", "trend_sign", "xs_corr_60")
LONG_FEATURES = ("ret_60", "ret_250", "vol_250", "dist_sma250")
CANDLE_FEATURES = ("upper_wick_frac", "lower_wick_frac", "body_frac", "pressure_5")
OTHER_INSTRUMENTS = {instrument: [other for other in INSTRUMENTS if other != instrument]
                     for instrument in INSTRUMENTS}


def cross_features(instrument):
    return tuple(f"other_{other}_{name}" for other in OTHER_INSTRUMENTS[instrument]
                 for name in ("ret_1", "ret_5", "vol_20"))


def feature_names(instrument, frame):
    calendar = ("tod_sin", "tod_cos") if frame == FRAME_HOURLY else ("dow_sin", "dow_cos")
    return (OWN_FEATURES + calendar + LONG_FEATURES + CANDLE_FEATURES
            + cross_features(instrument))


# --------------------------------------------------------------------------- frames

def aggregate_daily(hourly_bars):
    """Daily bars from the hourly series, by UTC date: one day's trading, by construction."""
    grouped = {}
    for bar in hourly_bars:
        day = datetime.datetime.fromtimestamp(bar["t"], datetime.timezone.utc).date()
        grouped.setdefault(day, []).append(bar)
    out = []
    for day in sorted(grouped):
        chunk = grouped[day]
        out.append({"t": int(datetime.datetime(day.year, day.month, day.day,
                                               tzinfo=datetime.timezone.utc).timestamp()),
                    "o": chunk[0]["o"], "h": max(bar["h"] for bar in chunk),
                    "l": min(bar["l"] for bar in chunk), "c": chunk[-1]["c"],
                    "hours": len(chunk)})
    return out


def load_frame(directory, frame):
    """Bars for one frame, plus the feature rows for every instrument."""
    bars = {}
    for instrument in INSTRUMENTS:
        if frame == FRAME_HOURLY:
            series = data.load_bars(directory, instrument, "1h")
        else:
            series = aggregate_daily(data.load_bars(directory, instrument, "1h"))
        if len(series) < 2:
            raise SystemExit(f"no bars for {instrument} {frame}: run own_model_data.py --fetch")
        bars[instrument] = series[:-1]
    return bars


def build_features(bars, frame):
    """The frozen 36 inputs per instrument, all from bars up to and including the decision bar."""
    rows = {}
    for instrument, series in bars.items():
        closes = [bar["c"] for bar in series]
        log_returns = [None] + [math.log(closes[index] / closes[index - 1])
                                for index in range(1, len(closes))]
        atr = data.wilder_atr(series, ATR_PERIOD)
        out = []
        for index, bar in enumerate(series):
            if index < LONG_LOOKBACK or atr[index] is None or atr[index] <= 0:
                continue
            window_20 = [value for value in log_returns[index - 19:index + 1] if value is not None]
            window_100 = [value for value in log_returns[index - 99:index + 1] if value is not None]
            window_250 = [value for value in log_returns[index - 249:index + 1] if value is not None]
            atr_window = [value for value in atr[index - ATR_PERCENTILE_WINDOW + 1:index + 1]
                          if value is not None]
            if len(window_20) < 20 or len(window_100) < 100 or len(window_250) < 250:
                continue
            if len(atr_window) < ATR_PERCENTILE_WINDOW:
                continue
            vol_20 = _stdev(window_20)
            vol_100 = _stdev(window_100)
            vol_250 = _stdev(window_250)
            if not vol_20 or not vol_100 or not vol_250:
                continue
            atr_value = atr[index]
            sma20 = _mean(closes[index - SMA_SHORT + 1:index + 1])
            sma100 = _mean(closes[index - SMA_LONG + 1:index + 1])
            sma250 = _mean(closes[index - SMA_EXTRA + 1:index + 1])
            span = bar["h"] - bar["l"]
            body = bar["c"] - bar["o"]
            upper_wick = bar["h"] - max(bar["c"], bar["o"])
            lower_wick = min(bar["c"], bar["o"]) - bar["l"]
            features = {
                "ret_1": log_returns[index],
                "ret_5": math.log(bar["c"] / closes[index - 5]),
                "ret_20": math.log(bar["c"] / closes[index - 20]),
                "ret_60": math.log(bar["c"] / closes[index - 60]),
                "ret_250": math.log(bar["c"] / closes[index - 250]),
                "vol_20": vol_20,
                "vol_100": vol_100,
                "vol_250": vol_250,
                "atr14_pct": atr_value / bar["c"],
                "range_atr": span / atr_value,
                "body_atr": body / atr_value,
                "close_location": ((bar["c"] - bar["l"]) / span) if span > 0 else 0.5,
                "dist_sma20": (bar["c"] - sma20) / atr_value,
                "dist_sma100": (bar["c"] - sma100) / atr_value,
                "dist_sma250": (bar["c"] - sma250) / atr_value,
                "atr_percentile_250": sum(1 for value in atr_window if value < atr_value)
                                      / (len(atr_window) - 1),
                "trend_sign": 1.0 if sma20 > sma100 else -1.0,
                "upper_wick_frac": upper_wick / span if span > 0 else 0.0,
                "lower_wick_frac": lower_wick / span if span > 0 else 0.0,
                "body_frac": body / span if span > 0 else 0.0,
                "pressure_5": sum((series[position]["c"] - series[position]["o"]) / atr[position]
                                  for position in range(index - 4, index + 1)
                                  if atr[position]) if index >= 4 else 0.0,
            }
            moment = datetime.datetime.fromtimestamp(bar["t"], datetime.timezone.utc)
            if frame == FRAME_HOURLY:
                angle = 2.0 * math.pi * moment.hour / 24.0
                features["tod_sin"] = math.sin(angle)
                features["tod_cos"] = math.cos(angle)
            else:
                angle = 2.0 * math.pi * moment.weekday() / 5.0
                features["dow_sin"] = math.sin(angle)
                features["dow_cos"] = math.cos(angle)
            out.append({"t": bar["t"], "close": bar["c"], "atr14": atr_value,
                        "ret_1": log_returns[index],
                        "features": features})
        rows[instrument] = out
    _add_cross_instrument(rows)
    return rows


def _add_cross_instrument(rows):
    """The other four instruments at the same timestamp, and the correlation with their mean."""
    by_time = {instrument: {row["t"]: row for row in series} for instrument, series in rows.items()}
    for instrument, series in rows.items():
        history = []
        for row in series:
            for other in OTHER_INSTRUMENTS[instrument]:
                peer = by_time.get(other, {}).get(row["t"])
                for name in ("ret_1", "ret_5"):
                    row["features"][f"other_{other}_{name}"] = peer["features"][name] if peer else 0.0
                row["features"][f"other_{other}_vol_20"] = peer["features"]["vol_20"] if peer else 0.0
            common = [by_time[other][row["t"]]["ret_1"] for other in OTHER_INSTRUMENTS[instrument]
                      if row["t"] in by_time.get(other, {})]
            history.append((row["ret_1"], _mean(common) if common else 0.0))
            window = history[-XS_CORR_WINDOW:]
            correlation = _correlation([pair[0] for pair in window], [pair[1] for pair in window])
            row["features"]["xs_corr_60"] = correlation if correlation is not None else 0.0
    return rows


def _mean(values):
    return sum(values) / len(values)


def _stdev(values):
    if len(values) < 2:
        return None
    average = _mean(values)
    return math.sqrt(sum((value - average) ** 2 for value in values) / (len(values) - 1))


def _correlation(xs, ys):
    if len(xs) != len(ys) or len(xs) < 3:
        return None
    mean_x, mean_y = _mean(xs), _mean(ys)
    covariance = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    variance_x = sum((x - mean_x) ** 2 for x in xs)
    variance_y = sum((y - mean_y) ** 2 for y in ys)
    if variance_x <= 0 or variance_y <= 0:
        return None
    return covariance / math.sqrt(variance_x * variance_y)


def add_forward(rows, horizon):
    """Forward return over `horizon` bars, raw and in units of the entry bar's own risk."""
    out = []
    for index in range(len(rows) - horizon):
        row = rows[index]
        forward = math.log(rows[index + horizon]["close"] / row["close"])
        out.append({**row, "fwd_ret": forward, "y": forward / row["features"]["atr14_pct"]})
    return out


# --------------------------------------------------------------------------- models

def fit_ridge(matrix, target, alpha=ALPHA):
    mean_x, scale = matrix.mean(axis=0), matrix.std(axis=0)
    scale[scale == 0] = 1.0
    standardised = (matrix - mean_x) / scale
    mean_y = float(target.mean())
    gram = standardised.T @ standardised + alpha * np.eye(standardised.shape[1])
    return {"mean_x": mean_x, "scale": scale, "mean_y": mean_y,
            "coefficients": np.linalg.solve(gram, standardised.T @ (target - mean_y))}


def fit_quantiles(matrix, target, quantiles=QUANTILES, iterations=QUANTILE_ITERATIONS,
                  step=QUANTILE_STEP, alpha=ALPHA):
    """Linear quantile regression by subgradient descent, on the fixed schedule.

    The penalty is divided by `n` so that `alpha` means the same thing here as it does in the
    closed-form ridge. The step shrinks as `step / sqrt(t + 1)`: fixed in advance, not tuned.
    """
    mean_x, scale = matrix.mean(axis=0), matrix.std(axis=0)
    scale[scale == 0] = 1.0
    design = (matrix - mean_x) / scale
    rows = design.shape[0]
    fitted = {}
    for quantile in quantiles:
        coefficients = np.zeros(design.shape[1])
        intercept = float(np.quantile(target, quantile))
        for iteration in range(iterations):
            prediction = design @ coefficients + intercept
            residual = quantile - (target < prediction).astype(float)
            gradient = design.T @ residual / rows + alpha * coefficients / rows
            rate = step / math.sqrt(iteration + 1.0)
            coefficients -= rate * gradient
            intercept -= rate * float(residual.mean())
        fitted[quantile] = {"coefficients": coefficients, "intercept": intercept,
                            "pinball_loss": round(_pinball(target, prediction, quantile), 6),
                            "constant_loss": round(_pinball(target,
                                                            np.full(rows, np.quantile(target, quantile)),
                                                            quantile), 6)}
    return {"mean_x": mean_x, "scale": scale, "quantiles": fitted}


def _pinball(actual, predicted, quantile):
    """The loss a quantile fit is supposed to minimise, on the rows it was fitted to."""
    residual = actual - predicted
    return float(np.mean(np.maximum(quantile * residual, (quantile - 1.0) * residual)))


def predict_quantiles(model, matrix, quantile):
    design = (matrix - model["mean_x"]) / model["scale"]
    cell = model["quantiles"][quantile]
    return design @ cell["coefficients"] + cell["intercept"]


def predict_ridge(model, matrix):
    return model["mean_y"] + ((matrix - model["mean_x"]) / model["scale"]) @ model["coefficients"]


def rank_target(rows):
    """Rank of the forward return within this fit's own training rows, mapped to (-1, 1).

    One instrument's training window at a time, so the ranks are that instrument's own and no
    fold sees another fold's distribution.
    """
    out = np.zeros(len(rows))
    values = [row["fwd_ret"] for row in rows]
    order = sorted(range(len(values)), key=lambda position: values[position])
    count = len(order)
    for rank, position in enumerate(order):
        out[position] = 2.0 * (rank + 0.5) / count - 1.0
    return out


# --------------------------------------------------------------------------- statistics

def _ranks(values):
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
    unique, inverse = np.unique(weeks, return_inverse=True)
    drawn = rng.integers(0, len(unique), size=len(unique))
    multiplicity = np.bincount(drawn, minlength=len(unique))[inverse]
    return np.repeat(np.arange(len(weeks)), multiplicity)


def clustered_mean(values, weeks, reps=BOOTSTRAP_REPS, seed=BOOTSTRAP_SEED):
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


def paired_ic_delta(sampled, base_key, reps=BOOTSTRAP_REPS, seed=BOOTSTRAP_SEED):
    """IC delta between two prediction columns on identical origins, clustered by week."""
    new_rows = [row for series in sampled.values() for row in series] if isinstance(sampled, dict) else sampled
    if not new_rows:
        return {"status": "no_rows"}
    realised = np.asarray([row["fwd_ret"] for row in new_rows])
    weeks = np.asarray([row["t"] // WEEK_SECONDS for row in new_rows])
    left = np.asarray([row["prediction"] for row in new_rows])
    right = np.asarray([row[base_key] for row in new_rows])
    left_ic, right_ic = _spearman(left, realised), _spearman(right, realised)
    if left_ic is None or right_ic is None:
        return {"status": "degenerate_series"}
    rng = np.random.default_rng(seed)
    draws = []
    for _ in range(reps):
        index = _cluster_draw(weeks, rng)
        if len(index) < 30:
            continue
        a, b = _spearman(left[index], realised[index]), _spearman(right[index], realised[index])
        if a is not None and b is not None:
            draws.append(a - b)
    draws.sort()
    return {"n": int(len(realised)), "weeks": int(len(np.unique(weeks))),
            "delta": round(left_ic - right_ic, 5),
            "ci_low": round(draws[int(0.025 * (len(draws) - 1))], 5) if draws else None,
            "ci_high": round(draws[int(0.975 * (len(draws) - 1))], 5) if draws else None,
            "reps": len(draws), "basis": "paired_week_clustered_bootstrap"}


# --------------------------------------------------------------------------- walk forward

def fold_schedule(axis, train_size, block, horizon):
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


def run_frame(bars, rows, frame, horizon):
    """One model per instrument: its twelve cross-instrument columns are its own.

    The first design pooled the five instruments because its target was a risk-normalised
    return that needed a common scale. This design's ranking head is fitted to each
    instrument's own within-fold ranks, which needs no common scale, and each instrument's
    twelve cross-instrument columns name different instruments, so a pooled design matrix
    would be positionally wrong. Per-instrument fits are therefore what the frozen feature
    list implies; the reporting still pools the instruments.
    """
    axis = sorted({row["t"] for row in rows[REFERENCE[frame]]})

    def position_of(stamp):
        return bisect.bisect_right(axis, stamp) - 1

    folds = fold_schedule(axis, TRAIN_SIZE[frame], BLOCK_SIZE[frame], horizon)
    predictions, fold_rows, seconds, losses = [], [], 0.0, []
    for fold_number, fold in enumerate(folds, start=1):
        started = time.time()
        fold_predictions = 0
        fold_training = 0
        for instrument, series in rows.items():
            names = feature_names(instrument, frame)
            train, predict = [], []
            for row in series:
                position = position_of(row["t"])
                if fold["train_lo"] <= position < fold["train_hi"]:
                    train.append(row)
                elif fold["predict_lo"] <= position < fold["predict_hi"]:
                    predict.append(row)
            if not train or not predict:
                continue
            train_matrix = np.asarray([[row["features"][name] for name in names] for row in train],
                                      dtype=float)
            predict_matrix = np.asarray([[row["features"][name] for name in names] for row in predict],
                                        dtype=float)
            ridge = fit_ridge(train_matrix, rank_target(train))
            quantiles = fit_quantiles(train_matrix,
                                      np.asarray([row["y"] for row in train], dtype=float))
            losses.append({quantile: {"pinball_loss": cell["pinball_loss"],
                                      "constant_loss": cell["constant_loss"]}
                           for quantile, cell in quantiles["quantiles"].items()})
            ranking = predict_ridge(ridge, predict_matrix)
            median = predict_quantiles(quantiles, predict_matrix, 0.50)
            low = predict_quantiles(quantiles, predict_matrix, 0.10)
            high = predict_quantiles(quantiles, predict_matrix, 0.90)
            for row, value, med, lo, hi in zip(predict, ranking, median, low, high):
                predictions.append({"symbol": instrument, "t": row["t"],
                                    "prediction": float(value), "median": float(med),
                                    "q10": float(lo), "q90": float(hi),
                                    "fwd_ret": row["fwd_ret"], "y": row["y"],
                                    "close": row["close"], "atr14": row["atr14"],
                                    "ret_1": row["ret_1"],
                                    "baseline": 1.0 if row["ret_1"] > 0 else (-1.0 if row["ret_1"] < 0 else 0.0),
                                    "fold": fold_number})
            fold_predictions += len(predict)
            fold_training += len(train)
        seconds += time.time() - started
        if fold_predictions:
            fold_rows.append({"fold": fold_number,
                              "train": f"{_iso(fold['train_from'])} -> {_iso(fold['train_to'])}",
                              "predict": f"{_iso(fold['predict_from'])} -> {_iso(fold['predict_to'])}",
                              "train_rows": fold_training, "predict_rows": fold_predictions})
    return {"predictions": predictions, "folds": fold_rows, "seconds": round(seconds, 2),
            "losses": losses}


def quantile_fit_diagnostics(losses):
    """Did the quantile head fit at all? Its loss against the constant-quantile baseline.

    A quantile model whose pinball loss is not below the loss of just predicting the training
    quantile has learned nothing about the distribution, and a coverage number from it would
    be describing the optimiser rather than the market.
    """
    if not losses:
        return {"status": "no_folds"}
    out = {}
    for quantile in sorted({float(key) for cell in losses for key in cell}):
        fitted = [cell[quantile]["pinball_loss"] for cell in losses if quantile in cell]
        constant = [cell[quantile]["constant_loss"] for cell in losses if quantile in cell]
        out[str(quantile)] = {
            "mean_pinball_loss": round(sum(fitted) / len(fitted), 6),
            "mean_constant_loss": round(sum(constant) / len(constant), 6),
            "folds_below_constant": sum(1 for a, b in zip(fitted, constant) if a < b),
            "folds": len(fitted),
        }
    return out


def _iso(stamp):
    return datetime.datetime.fromtimestamp(stamp, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M")


def stride_sample(predictions, horizon):
    by_symbol = {}
    for row in predictions:
        by_symbol.setdefault(row["symbol"], []).append(row)
    for series in by_symbol.values():
        series.sort(key=lambda row: row["t"])
    return {symbol: series[::horizon] for symbol, series in by_symbol.items()}


def ic_cells(sampled, minimum_samples=30):
    table = {}
    pooled_model, pooled_median, pooled_base, pooled_y = [], [], [], []
    for symbol, series in sorted(sampled.items()):
        model_pairs = [(row["prediction"], row["fwd_ret"]) for row in series]
        median_pairs = [(row["median"], row["fwd_ret"]) for row in series]
        base_pairs = [(1.0 if row["ret_1"] > 0 else (-1.0 if row["ret_1"] < 0 else 0.0),
                       row["fwd_ret"]) for row in series]
        coverage = sum(1 for row in series if row["q10"] <= row["y"] <= row["q90"]) / len(series)
        table[symbol] = {
            "ranking_head": information_coefficient(model_pairs, minimum_samples),
            "quantile_median": information_coefficient(median_pairs, minimum_samples),
            "sign_last": information_coefficient(base_pairs, minimum_samples),
            "coverage_q10_q90": round(coverage, 4),
        }
        pooled_model.extend(model_pairs)
        pooled_median.extend(median_pairs)
        pooled_base.extend(base_pairs)
        pooled_y.extend((row["q10"], row["q90"], row["y"]) for row in series)
    return {"by_instrument": table,
            "pooled": {"ranking_head": information_coefficient(pooled_model, minimum_samples),
                       "quantile_median": information_coefficient(pooled_median, minimum_samples),
                       "sign_last": information_coefficient(pooled_base, minimum_samples),
                       "coverage_q10_q90": round(sum(1 for low, high, value in pooled_y
                                                     if low <= value <= high) / len(pooled_y), 4)}}


def net_r_panel(bars, sampled, horizon):
    panels, pooled_r, pooled_weeks = {}, [], []
    for symbol, series in sorted(sampled.items()):
        series_bars = bars[symbol]
        position_of = {bar["t"]: position for position, bar in enumerate(series_bars)}
        blocks = data.three_day_frame(series_bars) if horizon == 3 else []
        atr_blocks = data.wilder_atr(blocks, ATR_PERIOD) if blocks else []
        rows_r = []
        gaps = []
        for row in series:
            index = position_of.get(row["t"])
            if index is None or index + horizon >= len(series_bars):
                continue
            if horizon == 3:
                block = index // 3 - 1
                if block < ATR_PERIOD - 1 or block >= len(atr_blocks) or not atr_blocks[block]:
                    continue
                atr_risk = atr_blocks[block]
            else:
                atr_risk = row["atr14"]
            if not atr_risk:
                continue
            direction = 1.0 if row["prediction"] > 0 else (-1.0 if row["prediction"] < 0 else 0.0)
            if not direction:
                continue
            entry = row["close"]
            exit_close = series_bars[index + horizon]["c"]
            stop_price = entry - STOP_ATR * atr_risk if direction > 0 else entry + STOP_ATR * atr_risk
            cost = cost_per_r(SPREAD_PCT[symbol], entry, stop_price)
            if cost is None:
                continue
            gross = direction * (exit_close - entry) / (STOP_ATR * atr_risk)
            rows_r.append({"net_r": gross - cost, "gross_r": gross, "cost_r": cost, "t": row["t"]})
            gaps.append(abs(series_bars[index + 1]["o"] / entry - 1.0) * 10000)
        values = np.asarray([row["net_r"] for row in rows_r])
        weeks = np.asarray([row["t"] // WEEK_SECONDS for row in rows_r])
        panels[symbol] = {
            "net_r": clustered_mean(values, weeks) if len(values) else {"n": 0},
            "gross_r_mean": round(float(np.mean([row["gross_r"] for row in rows_r])), 6) if rows_r else None,
            "cost_r_mean": round(float(np.mean([row["cost_r"] for row in rows_r])), 6) if rows_r else None,
            "mean_abs_gap_bp": round(sum(gaps) / len(gaps), 2) if gaps else None,
            "cost_basis": describe_all_in(spread_pct=SPREAD_PCT[symbol]),
        }
        pooled_r.extend(values)
        pooled_weeks.extend(weeks)
    return {"by_instrument": panels,
            "pooled": clustered_mean(np.asarray(pooled_r), np.asarray(pooled_weeks))
            if len(pooled_r) else {"n": 0}}


def break_even_panel(bars, sampled):
    """Measured IC against the break-even IC at the hourly cost, per instrument."""
    out = {}
    for symbol, series in sorted(sampled.items()):
        series_bars = bars[symbol]
        position_of = {bar["t"]: position for position, bar in enumerate(series_bars)}
        returns_r = []
        for row in series:
            index = position_of.get(row["t"])
            if index is None or index + 1 >= len(series_bars):
                continue
            stop = STOP_ATR * row["atr14"]
            returns_r.append((series_bars[index + 1]["c"] - row["close"]) / stop)
        if len(returns_r) < 3:
            continue
        mean = sum(returns_r) / len(returns_r)
        sd = math.sqrt(sum((value - mean) ** 2 for value in returns_r) / (len(returns_r) - 1))
        ic = information_coefficient([(row["prediction"], row["fwd_ret"]) for row in series])["ic"]
        out[symbol] = {"n": len(returns_r), "sd_return_r": round(sd, 4), "ic": ic,
                       "measured_cost_per_r_1h": MEASURED_1H_COST_PER_R[symbol],
                       "break_even_ic": round(MEASURED_1H_COST_PER_R[symbol] / sd, 4) if sd else None,
                       "edge_per_trade": round(ic * sd, 5) if ic is not None else None}
    return out


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default="/tmp/tsl")
    parser.add_argument("--out", default="/tmp/tsl/own_model_v2_result.json")
    parser.add_argument("--v1", default="/tmp/tsl/own_model_result.json")
    args = parser.parse_args(argv)

    v1_rows = {}
    if os.path.exists(args.v1):
        with open(args.v1, encoding="utf-8") as handle:
            v1 = json.load(handle)
        # The first design's hourly predictions are not in its JSON (only its tables are), so
        # the comparison against it is made on its reported IC, not re-predicted here. That is
        # stated in the result document rather than papered over.
        v1_rows = {"hourly_ic": v1["frames"]["1h"]["1h_h1"]["ic"]["pooled"]["model"]["ic"],
                   "hourly_n": v1["frames"]["1h"]["1h_h1"]["ic"]["pooled"]["model"]["n"]}

    result = {"model_id": MODEL_ID, "model_display_name": MODEL_DISPLAY_NAME,
              "alpha": ALPHA, "quantiles": list(QUANTILES),
              "quantile_iterations": QUANTILE_ITERATIONS, "quantile_step": QUANTILE_STEP,
              "train_size": TRAIN_SIZE, "block_size": BLOCK_SIZE, "spread_pct": SPREAD_PCT,
              "v1_reported": v1_rows, "frames": {}}
    for frame, horizons in FRAME_HORIZONS.items():
        bars = load_frame(args.data, frame)
        rows = build_features(bars, frame)
        result["frames"][frame] = {"feature_count": len(feature_names(INSTRUMENTS[0], frame)),
                                   "row_counts": {symbol: len(series) for symbol, series in rows.items()}}
        for horizon in horizons:
            with_forward = {symbol: add_forward(series, horizon) for symbol, series in rows.items()}
            run = run_frame(bars, with_forward, frame, horizon)
            sampled = stride_sample(run["predictions"], horizon)
            key = f"{frame}_h{horizon}"
            cell = {"horizon_bars": horizon, "folds": run["folds"], "fold_count": len(run["folds"]),
                    "prediction_count": len(run["predictions"]),
                    "sample_count": sum(len(series) for series in sampled.values()),
                    "seconds": run["seconds"],
                    "seconds_per_fold": round(run["seconds"] / max(len(run["folds"]), 1), 2),
                    "ic": ic_cells(sampled),
                    "quantile_fit": quantile_fit_diagnostics(run["losses"]),
                    "delta_vs_sign_last": paired_ic_delta(sampled, "baseline")}
            if frame == FRAME_HOURLY:
                cell["break_even"] = break_even_panel(bars, sampled)
            if horizon == 3 or (frame == FRAME_DAILY and horizon == 1):
                cell["net_r"] = net_r_panel(bars, sampled, horizon)
            result["frames"][frame][key] = cell
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, sort_keys=True)
    print("wrote", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
