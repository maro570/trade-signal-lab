"""Mizan on bid/ask bars: same design, real spread, four horizons.

Fixed by `docs/OWN_MODEL_V4_PREREGISTRATION.md`. The features, the model, `alpha`, the purge
and the risk unit are Mizan's; the data and the cost are what changed. Cost is charged twice,
side by side: once with the spread measured on the entry bar from the bid/ask files, once with
the spread this project has been assuming.

The hourly history is 141k bars per instrument, so the work is staged: `--stage build` computes
and caches one instrument's base features at a time, `--stage fit` walks forward one instrument
at a time, holding only the instrument it is fitting in memory. The cross-instrument inputs are
composed at fit time from a small index of the other instruments' three inputs, so nothing has
to keep five full feature tables resident at once.

Usage:
  python3 research/own_model_v4.py --data /tmp/evt --stage build --frame 1h --symbols EURUSD,GBPUSD,XAUUSD
  python3 research/own_model_v4.py --data /tmp/evt --stage build --frame 1h --symbols USDJPY,AUDUSD
  python3 research/own_model_v4.py --data /tmp/evt --stage build --frame 1d
  python3 research/own_model_v4.py --data /tmp/evt --stage fit --out /tmp/evt/own_model_v4_result.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from backend.all_in_cost import cost_per_r, describe_all_in  # noqa: E402
from research import own_model_v2 as v2  # noqa: E402
from research import own_model_v4_data as v4data  # noqa: E402

INSTRUMENTS = v4data.INSTRUMENTS
FRAME_HOURLY, FRAME_DAILY = "1h", "1d"
HORIZONS = {FRAME_HOURLY: (1,), FRAME_DAILY: (1, 3, 10)}
TRAIN_SIZE = {FRAME_HOURLY: 8000, FRAME_DAILY: 1000}
BLOCK_SIZE = {FRAME_HOURLY: 1000, FRAME_DAILY: 250}
REFERENCE = {FRAME_HOURLY: "EURUSD", FRAME_DAILY: "EURUSD"}
ALPHA = 10.0
STOP_ATR = 1.5
WEEK_SECONDS = v2.WEEK_SECONDS
ASSUMED_SPREAD_PCT = {"EURUSD": 0.00485, "GBPUSD": 0.00483, "USDJPY": 0.00803,
                      "AUDUSD": 0.01468, "XAUUSD": 0.00648}
CROSS_NAMES = ("ret_1", "ret_5", "vol_20")


def base_path(directory, symbol, frame):
    return os.path.join(directory, f"base_{symbol}_{frame}.json")


def bars_for_model(directory, symbol, frame):
    """Bid OHLC bars in the shape the frozen feature builder expects."""
    served = "H1" if frame == FRAME_HOURLY else "D1"
    out = []
    for bar in v4data.load_bars(directory, symbol, served):
        if not bar["bo"] or not bar["bc"]:
            continue
        out.append({"t": bar["t"], "o": bar["bo"], "h": bar["bh"], "l": bar["bl"],
                    "c": bar["bc"]})
    return out


def build_stage(directory, frame, symbols):
    """One instrument at a time: its own 24 inputs, cached, without the cross columns."""
    for symbol in symbols:
        path = base_path(directory, symbol, frame)
        if os.path.exists(path):
            print("cached", symbol, frame, flush=True)
            continue
        rows = v2.build_features({symbol: bars_for_model(directory, symbol, frame)}, frame)[symbol]
        payload = [{"t": row["t"], "close": row["close"], "atr14": row["atr14"],
                    "ret_1": row["ret_1"],
                    "f": {name: value for name, value in row["features"].items()
                          if not name.startswith("other_") and name != "xs_corr_60"}}
                   for row in rows]
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)
        print("built", symbol, frame, len(payload), "rows", flush=True)


def cross_index(directory, frame):
    """t -> each instrument's (ret_1, ret_5, vol_20), the three inputs the peers contribute."""
    index = {}
    for symbol in INSTRUMENTS:
        path = base_path(directory, symbol, frame)
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as handle:
            rows = json.load(handle)
        index[symbol] = {row["t"]: (row["f"]["ret_1"], row["f"]["ret_5"], row["f"]["vol_20"])
                         for row in rows}
    return index


def compose(symbol, rows, index, frame):
    """The 36-column matrix: own inputs, the peers' twelve, and the correlation with their mean."""
    names = v2.feature_names(symbol, frame)
    others = [other for other in INSTRUMENTS if other != symbol]
    matrix = np.zeros((len(rows), len(names)))
    closes = np.zeros(len(rows))
    atr = np.zeros(len(rows))
    stamps = np.zeros(len(rows), dtype=np.int64)
    ret_1 = np.zeros(len(rows))
    history = []
    for position, row in enumerate(rows):
        features = dict(row["f"])
        for slot, other in enumerate(others, start=1):
            peer = index.get(other, {}).get(row["t"])
            for name in CROSS_NAMES:
                features[f"other_{other}_{name}"] = (peer[CROSS_NAMES.index(name)] if peer else 0.0)
        common = [index[other][row["t"]][0] for other in others
                  if row["t"] in index.get(other, {})]
        history.append((row["ret_1"], float(np.mean(common)) if common else 0.0))
        window = history[-v2.XS_CORR_WINDOW:]
        features["xs_corr_60"] = _correlation([pair[0] for pair in window],
                                              [pair[1] for pair in window]) or 0.0
        matrix[position] = [features[name] for name in names]
        closes[position] = row["close"]
        atr[position] = row["atr14"]
        stamps[position] = row["t"]
        ret_1[position] = row["ret_1"]
    return {"names": names, "matrix": matrix, "close": closes, "atr14": atr,
            "t": stamps, "ret_1": ret_1}


def _correlation(xs, ys):
    if len(xs) < 3:
        return None
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    vx = sum((x - mx) ** 2 for x in xs)
    vy = sum((y - my) ** 2 for y in ys)
    if vx <= 0 or vy <= 0:
        return None
    return cov / (vx * vy) ** 0.5


def forward_returns(series, horizon):
    """Forward log return and its rank within this instrument's own training rows later."""
    close = series["close"]
    n = len(close) - horizon
    forward = np.log(close[horizon:horizon + n] / close[:n])
    risk = STOP_ATR * series["atr14"][:n]
    return {"t": series["t"][:n], "close": close[:n], "atr14": series["atr14"][:n],
            "ret_1": series["ret_1"][:n], "matrix": series["matrix"][:n],
            "fwd_ret": forward, "risk": risk}


def rank_target(values):
    order = np.argsort(values, kind="mergesort")
    ranks = np.empty(len(values))
    ranks[order] = np.arange(1, len(values) + 1)
    return 2.0 * (ranks - 0.5) / len(values) - 1.0


def walk_forward(series, axis, frame, horizon):
    folds = v2.fold_schedule(axis, TRAIN_SIZE[frame], BLOCK_SIZE[frame], horizon)
    import bisect
    positions = np.searchsorted(axis, series["t"], side="right") - 1
    predictions = []
    fold_rows = []
    for fold_number, fold in enumerate(folds, start=1):
        train = (positions >= fold["train_lo"]) & (positions < fold["train_hi"])
        predict = (positions >= fold["predict_lo"]) & (positions < fold["predict_hi"])
        if train.sum() < 200 or not predict.any():
            continue
        model = v2.fit_ridge(series["matrix"][train], rank_target(series["fwd_ret"][train]))
        outputs = v2.predict_ridge(model, series["matrix"][predict])
        for position, value in zip(np.flatnonzero(predict), outputs):
            predictions.append((int(series["t"][position]), float(value),
                                float(series["fwd_ret"][position]), float(series["close"][position]),
                                float(series["risk"][position]), float(series["ret_1"][position]),
                                fold_number))
        fold_rows.append({"fold": fold_number, "train_rows": int(train.sum()),
                          "predict_rows": int(predict.sum())})
    return predictions, fold_rows


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default="/tmp/evt")
    parser.add_argument("--stage", default="fit", choices=("build", "fit"))
    parser.add_argument("--frame", default="1h")
    parser.add_argument("--symbols", default=",".join(INSTRUMENTS))
    parser.add_argument("--out", default="/tmp/evt/own_model_v4_result.json")
    args = parser.parse_args(argv)
    if args.stage == "build":
        build_stage(args.data, args.frame, [s for s in args.symbols.split(",") if s])
        return 0

    index_hourly = cross_index(args.data, FRAME_HOURLY)
    index_daily = cross_index(args.data, FRAME_DAILY)
    spreads_hourly = {symbol: {row["t"]: row["spread"] for row in
                               v4data.spread_series(v4data.load_bars(args.data, symbol, "H1"))}
                      for symbol in INSTRUMENTS}
    spreads_daily = {symbol: {bar["t"]: bar["ac"] - bar["bc"]
                              for bar in v4data.load_bars(args.data, symbol, "D1")}
                     for symbol in INSTRUMENTS}

    result = {"source": v4data.URL, "instruments": list(INSTRUMENTS), "alpha": ALPHA,
              "train_size": TRAIN_SIZE, "block_size": BLOCK_SIZE,
              "assumed_spread_pct": ASSUMED_SPREAD_PCT, "frames": {}}
    for frame, index, spreads in ((FRAME_HOURLY, index_hourly, spreads_hourly),
                                  (FRAME_DAILY, index_daily, spreads_daily)):
        axis_source = json.load(open(base_path(args.data, REFERENCE[frame], frame)))
        axis = [row["t"] for row in axis_source]
        del axis_source
        result["frames"][frame] = {"row_counts": {}, "results": {}}
        for horizon in HORIZONS[frame]:
            cells = {}
            pooled = []
            pooled_measured, pooled_assumed, pooled_weeks = [], [], []
            for symbol in INSTRUMENTS:
                path = base_path(args.data, symbol, frame)
                if not os.path.exists(path):
                    continue
                with open(path, encoding="utf-8") as handle:
                    rows = json.load(handle)
                series = forward_returns(compose(symbol, rows, index, frame), horizon)
                result["frames"][frame]["row_counts"][symbol] = len(series["t"])
                predictions, folds = walk_forward(series, axis, frame, horizon)
                sampled = predictions[::horizon]
                ic = _ic([(row[1], row[2]) for row in sampled])
                base = _ic([(row[5], row[2]) for row in sampled])
                net = _net(sampled, spreads[symbol], symbol)
                pooled_measured.extend(net.pop("measured_values", []))
                pooled_assumed.extend(net.pop("assumed_values", []))
                pooled_weeks.extend(net.pop("weeks_values", []))
                cells[symbol] = {"ic": ic, "sign_last": base, "net_r": net,
                                 "folds": len(folds),
                                 "sample": len(sampled)}
                pooled.extend((value, forward, base_value) for _t, value, forward, _c, _r, base_value, _f in sampled)
                del rows, series
            pooled_ic = _ic([(value, forward) for value, forward, _b in pooled])
            pooled_base = _ic([(base, forward) for _v, forward, base in pooled])
            pooled_net = {}
            if pooled_measured:
                pooled_net = {
                    "measured": v2.clustered_mean(np.asarray(pooled_measured),
                                                  np.asarray(pooled_weeks)),
                    "assumed": v2.clustered_mean(np.asarray(pooled_assumed),
                                                 np.asarray(pooled_weeks))}
            result["frames"][frame]["results"][f"h{horizon}"] = {
                "horizon": horizon, "by_instrument": cells,
                "pooled": {"ic": pooled_ic, "sign_last": pooled_base,
                           "sample": len(pooled), "net_r": pooled_net}}
            print(frame, horizon, "done", pooled_ic.get("ic"), flush=True)
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, sort_keys=True)
    print("wrote", args.out)
    return 0


def _ic(pairs):
    from research.forecast_ic import information_coefficient
    return information_coefficient([(float(a), float(b)) for a, b in pairs])


def _net(sampled, spread_map, symbol):
    """Net R at the measured spread and at the assumed one, and the spread each trade paid."""
    measured, assumed, spreads, weeks = [], [], [], []
    for stamp, value, forward, close, risk, _base, _fold in sampled:
        direction = 1.0 if value > 0 else (-1.0 if value < 0 else 0.0)
        if not direction or not risk:
            continue
        spread = spread_map.get(stamp)
        if spread is None:
            continue
        stop = close - direction * risk
        measured_cost = cost_per_r(spread / close * 100.0, close, stop)
        assumed_cost = cost_per_r(ASSUMED_SPREAD_PCT[symbol], close, stop)
        if measured_cost is None or assumed_cost is None:
            continue
        gross = direction * forward * close / risk
        measured.append(gross - measured_cost)
        assumed.append(gross - assumed_cost)
        spreads.append(spread / close * 10000.0)
        weeks.append(stamp // WEEK_SECONDS)
    if not measured:
        return {"n": 0, "measured_values": [], "assumed_values": [], "weeks_values": []}
    return {"n": len(measured), "weeks": len(set(weeks)),
            "measured_values": measured, "assumed_values": assumed, "weeks_values": weeks,
            "measured": v2.clustered_mean(np.asarray(measured), np.asarray(weeks)),
            "assumed": v2.clustered_mean(np.asarray(assumed), np.asarray(weeks)),
            "mean_spread_bp": round(float(np.mean(spreads)), 3),
            "median_spread_bp": round(float(np.median(spreads)), 3),
            "assumed_spread_bp": round(ASSUMED_SPREAD_PCT[symbol] * 100.0, 3),
            "cost_basis": describe_all_in(spread_pct=ASSUMED_SPREAD_PCT[symbol])}


if __name__ == "__main__":
    raise SystemExit(main())
