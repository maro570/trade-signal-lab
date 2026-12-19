"""The multi-day horizon, on official reference rates: data, features, walk-forward, cost.

Everything is fixed by `docs/OWN_MODEL_V3_PREREGISTRATION.md`, committed before this ran: the
ECB source, the four instruments, the 20 closes-only inputs, the risk unit, the folds, the
spread basis and the four-part pass bar.

Why this exists: the two hourly designs could not measure a three-day horizon. Two years of
hourly bars give about 170 non-overlapping three-day windows per instrument; 27 years of daily
reference rates give thousands. Cost per R at three days is 0.0017-0.0058 against 0.021-0.119
at one hour, so the horizon is where an IC of 0.02-0.03 could actually pay.

Swap is not observable offline and is therefore not charged. The net R here is before swap, and
the breakeven swap per night is reported beside it.

Usage:
  python3 research/own_model_v3.py --fetch --data /tmp/ecb --out /tmp/ecb/own_model_v3_result.json
"""
from __future__ import annotations

import argparse
import datetime
import io
import json
import math
import os
import sys
import urllib.request
import zipfile

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from backend.all_in_cost import cost_per_r, describe_all_in  # noqa: E402
from research import own_model_v2 as v2  # noqa: E402
from research.forecast_ic import information_coefficient  # noqa: E402

ECB_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.zip"
INSTRUMENTS = ("EURUSD", "GBPUSD", "USDJPY", "AUDUSD")
HORIZONS = (3, 5, 10)
TRAIN_SIZE = 1000
BLOCK_SIZE = 250
ALPHA = 10.0
STOP_ATR = 1.5
SIGMA_WINDOW = 20
SMA_50, SMA_200 = 50, 200
XS_CORR_WINDOW = 60
MIN_ROWS = 250
SPREAD_PCT = {"EURUSD": 0.00485, "GBPUSD": 0.00483, "USDJPY": 0.00803, "AUDUSD": 0.01468}
FEATURES = ("ret_1", "ret_5", "ret_20", "ret_60", "ret_250", "vol_20", "vol_60", "vol_250",
            "z_sma50", "z_sma200", "trend_sign", "xs_corr_60",
            "other_ret_5_1", "other_ret_5_2", "other_ret_5_3",
            "other_ret_20_1", "other_ret_20_2", "other_ret_20_3")


# --------------------------------------------------------------------------- data

def fetch_ecb(path):
    """The ECB's full reference-rate history, as one CSV, straight from the source."""
    request = urllib.request.Request(ECB_URL, headers={"User-Agent": "Mozilla/5.0"})
    raw = urllib.request.urlopen(request, timeout=90).read()
    archive = zipfile.ZipFile(io.BytesIO(raw))
    name = archive.namelist()[0]
    text = archive.read(name).decode("utf-8", "replace")
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return text


def parse_ecb(text):
    """Rows of {date, USD, GBP, JPY, AUD} in units of currency per euro, oldest first."""
    lines = [line for line in text.splitlines() if line.strip()]
    header = lines[0].split(",")
    wanted = {"USD": header.index("USD"), "GBP": header.index("GBP"),
              "JPY": header.index("JPY"), "AUD": header.index("AUD")}
    rows = []
    for line in lines[1:]:
        parts = line.split(",")
        if len(parts) < len(header):
            continue
        try:
            stamp = datetime.date.fromisoformat(parts[0])
            values = {name: float(parts[position]) for name, position in wanted.items()
                      if parts[position] not in ("N/A", "")}
        except (ValueError, IndexError):
            continue
        if len(values) < 4:
            continue
        rows.append({"date": stamp, "t": int(datetime.datetime(stamp.year, stamp.month, stamp.day,
                                                               tzinfo=datetime.timezone.utc).timestamp()),
                     "USD": values["USD"], "GBP": values["GBP"],
                     "JPY": values["JPY"], "AUD": values["AUD"]})
    rows.sort(key=lambda row: row["t"])
    return rows


def build_series(rows):
    """The four instruments as close series, aligned by construction on the same rows."""
    out = {}
    for instrument in INSTRUMENTS:
        series = []
        for row in rows:
            if instrument == "EURUSD":
                price = row["USD"]
            elif instrument == "GBPUSD":
                price = row["USD"] / row["GBP"]
            elif instrument == "USDJPY":
                price = row["JPY"] / row["USD"]
            else:
                price = row["USD"] / row["AUD"]
            series.append({"t": row["t"], "c": price})
        out[instrument] = series
    return out


# --------------------------------------------------------------------------- features

def build_features(series):
    rows = {}
    for instrument, bars in series.items():
        closes = [bar["c"] for bar in bars]
        log_returns = [None] + [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]
        out = []
        for index, bar in enumerate(bars):
            if index < MIN_ROWS:
                continue
            window_20 = [value for value in log_returns[index - 19:index + 1] if value is not None]
            window_60 = [value for value in log_returns[index - 59:index + 1] if value is not None]
            window_250 = [value for value in log_returns[index - 249:index + 1] if value is not None]
            if len(window_20) < 20 or len(window_60) < 60 or len(window_250) < 250:
                continue
            sigma_20 = _stdev(window_20)
            vol_60, vol_250 = _stdev(window_60), _stdev(window_250)
            if not sigma_20 or not vol_60 or not vol_250:
                continue
            sma50 = _mean(closes[index - SMA_50 + 1:index + 1])
            sma200 = _mean(closes[index - SMA_200 + 1:index + 1])
            scale_50 = bar["c"] * sigma_20 * math.sqrt(SMA_50)
            scale_200 = bar["c"] * sigma_20 * math.sqrt(SMA_200)
            out.append({"t": bar["t"], "close": bar["c"], "sigma_20": sigma_20,
                        "ret_1": log_returns[index],
                        "features": {
                            "ret_1": log_returns[index],
                            "ret_5": math.log(bar["c"] / closes[index - 5]),
                            "ret_20": math.log(bar["c"] / closes[index - 20]),
                            "ret_60": math.log(bar["c"] / closes[index - 60]),
                            "ret_250": math.log(bar["c"] / closes[index - 250]),
                            "vol_20": sigma_20,
                            "vol_60": vol_60,
                            "vol_250": vol_250,
                            "z_sma50": (bar["c"] - sma50) / scale_50 if scale_50 else 0.0,
                            "z_sma200": (bar["c"] - sma200) / scale_200 if scale_200 else 0.0,
                            "trend_sign": 1.0 if sma50 > sma200 else -1.0,
                        }})
        rows[instrument] = out
    _add_cross(rows)
    return rows


def _add_cross(rows):
    by_time = {instrument: {row["t"]: row for row in series} for instrument, series in rows.items()}
    for instrument, series in rows.items():
        others = [other for other in INSTRUMENTS if other != instrument]
        history = []
        for row in series:
            for position, other in enumerate(others, start=1):
                peer = by_time[other].get(row["t"])
                row["features"][f"other_ret_5_{position}"] = peer["features"]["ret_5"] if peer else 0.0
                row["features"][f"other_ret_20_{position}"] = peer["features"]["ret_20"] if peer else 0.0
            common = [by_time[other][row["t"]]["ret_1"] for other in others if row["t"] in by_time[other]]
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
    """Forward return and the risk unit: 1.5 x sigma_20 x sqrt(h) in price terms."""
    out = []
    for index in range(len(rows) - horizon):
        row = rows[index]
        forward = math.log(rows[index + horizon]["close"] / row["close"])
        risk = STOP_ATR * row["close"] * row["sigma_20"] * math.sqrt(horizon)
        out.append({**row, "fwd_ret": forward, "risk": risk,
                    "risk_pct": risk / row["close"] * 100.0,
                    "y": forward / (risk / row["close"])})
    return out


# --------------------------------------------------------------------------- walk forward

def run(rows, horizon):
    axis = [row["t"] for row in rows["EURUSD"]]
    folds = v2.fold_schedule(axis, TRAIN_SIZE, BLOCK_SIZE, horizon)
    predictions, fold_rows = [], []
    for fold_number, fold in enumerate(folds, start=1):
        fold_predictions = 0
        fold_training = 0
        for instrument, series in rows.items():
            train, predict = [], []
            for row in series:
                if fold["train_lo"] <= _position(axis, row["t"]) < fold["train_hi"]:
                    train.append(row)
                elif fold["predict_lo"] <= _position(axis, row["t"]) < fold["predict_hi"]:
                    predict.append(row)
            if len(train) < 50 or not predict:
                continue
            matrix = np.asarray([[row["features"][name] for name in FEATURES] for row in train])
            future = np.asarray([[row["features"][name] for name in FEATURES] for row in predict])
            model = v2.fit_ridge(matrix, v2.rank_target(train))
            outputs = v2.predict_ridge(model, future)
            for row, value in zip(predict, outputs):
                predictions.append({"symbol": instrument, "t": row["t"],
                                    "prediction": float(value), "fwd_ret": row["fwd_ret"],
                                    "close": row["close"], "risk": row["risk"],
                                    "risk_pct": row["risk_pct"], "ret_1": row["ret_1"],
                                    "baseline": 1.0 if row["ret_1"] > 0 else (-1.0 if row["ret_1"] < 0 else 0.0),
                                    "fold": fold_number})
            fold_predictions += len(predict)
            fold_training += len(train)
        if fold_predictions:
            fold_rows.append({"fold": fold_number,
                              "train": f"{_iso(fold['train_from'])} -> {_iso(fold['train_to'])}",
                              "predict": f"{_iso(fold['predict_from'])} -> {_iso(fold['predict_to'])}",
                              "train_rows": fold_training, "predict_rows": fold_predictions})
    return {"predictions": predictions, "folds": fold_rows}


def _position(axis, stamp):
    import bisect
    return bisect.bisect_right(axis, stamp) - 1


def _iso(stamp):
    return datetime.datetime.fromtimestamp(stamp, datetime.timezone.utc).strftime("%Y-%m-%d")


def stride_sample(predictions, horizon):
    by_symbol = {}
    for row in predictions:
        by_symbol.setdefault(row["symbol"], []).append(row)
    for series in by_symbol.values():
        series.sort(key=lambda row: row["t"])
    return {symbol: series[::horizon] for symbol, series in by_symbol.items()}


def ic_cells(sampled):
    table = {}
    pooled_model, pooled_base = [], []
    for symbol, series in sorted(sampled.items()):
        model = information_coefficient([(row["prediction"], row["fwd_ret"]) for row in series])
        base = information_coefficient([(row["baseline"], row["fwd_ret"]) for row in series])
        table[symbol] = {"model": model, "sign_last": base,
                         "zero": {"n": model["n"], "ic": None, "status": "constant_prediction_no_information"}}
        pooled_model.extend((row["prediction"], row["fwd_ret"]) for row in series)
        pooled_base.extend((row["baseline"], row["fwd_ret"]) for row in series)
    return {"by_instrument": table,
            "pooled": {"model": information_coefficient(pooled_model),
                       "sign_last": information_coefficient(pooled_base),
                       "zero": {"n": len(pooled_model), "ic": None,
                                "status": "constant_prediction_no_information"}}}


def net_r_panel(rows, sampled, horizon):
    """Net R before swap, plus the breakeven swap per night, per instrument and pooled."""
    panels, pooled_r, pooled_weeks, pooled_breakeven = {}, [], [], []
    for symbol, series in sorted(sampled.items()):
        full = rows[symbol]
        position_of = {row["t"]: index for index, row in enumerate(full)}
        values, weeks, breakevens = [], [], []
        for row in series:
            index = position_of.get(row["t"])
            if index is None or index + horizon >= len(full):
                continue
            direction = 1.0 if row["prediction"] > 0 else (-1.0 if row["prediction"] < 0 else 0.0)
            if not direction:
                continue
            entry, exit_close = row["close"], full[index + horizon]["close"]
            stop = entry - direction * row["risk"]
            cost = cost_per_r(SPREAD_PCT[symbol], entry, stop)
            if cost is None:
                continue
            gross = direction * (exit_close - entry) / row["risk"]
            net = gross - cost
            nights = max(1, round((full[index + horizon]["t"] - row["t"]) / 86400))
            values.append({"net_r": net, "gross_r": gross, "cost_r": cost, "t": row["t"],
                           "breakeven_swap_pct": net * row["risk_pct"] / nights})
            weeks.append(row["t"] // v2.WEEK_SECONDS)
            breakevens.append(net * row["risk_pct"] / nights)
        panels[symbol] = {
            "net_r": v2.clustered_mean(np.asarray([row["net_r"] for row in values]),
                                       np.asarray(weeks)) if values else {"n": 0},
            "gross_r_mean": round(float(np.mean([row["gross_r"] for row in values])), 6) if values else None,
            "cost_r_mean": round(float(np.mean([row["cost_r"] for row in values])), 6) if values else None,
            "breakeven_swap_pct_median": round(float(np.median(breakevens)), 6) if breakevens else None,
            "cost_basis": describe_all_in(spread_pct=SPREAD_PCT[symbol]),
        }
        pooled_r.extend(row["net_r"] for row in values)
        pooled_weeks.extend(weeks)
        pooled_breakeven.extend(breakevens)
    pooled = (v2.clustered_mean(np.asarray(pooled_r), np.asarray(pooled_weeks))
              if pooled_r else {"n": 0})
    pooled["breakeven_swap_pct_median"] = (round(float(np.median(pooled_breakeven)), 6)
                                           if pooled_breakeven else None)
    return {"by_instrument": panels, "pooled": pooled}


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default="/tmp/ecb")
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--out", default="/tmp/ecb/own_model_v3_result.json")
    args = parser.parse_args(argv)
    path = os.path.join(args.data, "eurofxref-hist.csv")
    if args.fetch or not os.path.exists(path):
        text = fetch_ecb(path)
    else:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    ecb_rows = parse_ecb(text)
    series = build_series(ecb_rows)
    rows = build_features(series)
    result = {"source": ECB_URL, "instruments": list(INSTRUMENTS), "alpha": ALPHA,
              "train_size": TRAIN_SIZE, "block_size": BLOCK_SIZE, "features": list(FEATURES),
              "spread_pct": SPREAD_PCT,
              "coverage": {"first": _iso(ecb_rows[0]["t"]), "last": _iso(ecb_rows[-1]["t"]),
                           "ecb_rows": len(ecb_rows),
                           "feature_rows": {symbol: len(value) for symbol, value in rows.items()}},
              "frames": {}}
    for horizon in HORIZONS:
        with_forward = {symbol: add_forward(value, horizon) for symbol, value in rows.items()}
        run_result = run(with_forward, horizon)
        sampled = stride_sample(run_result["predictions"], horizon)
        cell = {"horizon": horizon, "folds": run_result["folds"],
                "fold_count": len(run_result["folds"]),
                "prediction_count": len(run_result["predictions"]),
                "sample_count": sum(len(value) for value in sampled.values()),
                "ic": ic_cells(sampled),
                "delta_vs_sign_last": v2.paired_ic_delta(sampled, "baseline")}
        if horizon == 3:
            cell["net_r"] = net_r_panel(with_forward, sampled, horizon)
        result["frames"][f"h{horizon}"] = cell
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, sort_keys=True)
    print("wrote", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
