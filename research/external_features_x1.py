#!/usr/bin/env python3
"""X1 - does information from outside price add anything at a 4h horizon?

Research only. Reads local CSVs, writes a JSON report, imports no runtime module,
calls no broker endpoint, mutates nothing on the server.

Design, fixed before any result was seen:

  Arms   A  equal-weight eight engines (today's behaviour)
         B  ridge on the engine forecasts only
         C  ridge on the external features only
         D  ridge on both
  Split  rolling 12-month train, next calendar month test, walk forward
  Null   random walk (zero return)
  Shift  every external feature moved +1 day: any gain must vanish
         moved -1 day: the gain must not improve

Feature groups, four, fixed in advance:

  time    hour sin/cos, day-of-week, London/NY overlap
  event   minutes to next high-impact release, in-release window
  cross   previous completed bar: gold, silver, VIX, US 2y, US-EA 2y spread
  regime  realised-vol percentile, VIX percentile, spread percentile

Point-in-time rules:

  * a daily series is usable from the next UTC day unless its CSV carries a
    published_at column, in which case that timestamp is used
  * engine forecasts are usable at the bar they were written for
  * scheduled release times are known in advance, so reading the next release
    time at a bar close is not lookahead

Input contract, all CSV, all under --data (default research/data/x1):

  panel.csv    the bench panel: series,frame,origin_ts,origin_close,actual_close,
               has_outcome,<engine>_forecast - preferred, it carries the engine arms
  bars.csv     ts,open,high,low,close[,volume][,spread]
  gold.csv     ts,close          silver.csv  ts,close
  vix.csv      date,close        us2y.csv    date,value     ea2y.csv  date,value
  events.csv   ts,currency,importance,name
  engines.csv  ts,model,forecast_close[,origin_close]

Usage:
  python3 research/external_features_x1.py --self-test
  python3 research/external_features_x1.py --data research/data/x1 --out report.json
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from datetime import datetime, timezone
from pathlib import Path

try:
    import numpy as np
except ModuleNotFoundError:  # the research image has it; the app image may not
    raise SystemExit(
        "numpy is required. It is in research/requirements.txt - run this with the "
        "research environment, or install that file in an isolated venv.")

HORIZON_BARS = 1          # csv mode: one bar ahead
PANEL_HORIZON_BARS = 3    # bench panel: the close three candles after the origin
MIN_TRAIN_BARS = 500
MIN_BETS = 500            # non-overlapping bets before any verdict is worth reading
RELEASE_WINDOW_MIN = 30   # +/- around a high-impact print
DAY_SECONDS = 86400

# What counts as "information from outside price": everything else is either the
# pair's own bars or something we already have for free (session time, broker spread
# and volume). The question is whether external adds on top of that, not on top of
# nothing, so the price-only arm is the comparison that matters.
OWN_FEATURES = {"rvol_pct", "spread_pct", "volume_pct",
                "hour_sin", "hour_cos", "dow", "london_ny"}

FEATURE_GROUPS = {
    "time": ["hour_sin", "hour_cos", "dow", "london_ny"],
    "event": ["minutes_to_release", "in_release_window"],
    "cross": ["gold_ret", "silver_ret", "vix_chg", "us2y_chg", "spread_2y_chg"],
    "regime": ["rvol_pct", "vix_pct", "spread_pct", "volume_pct"],
}


# --------------------------------------------------------------------------- io

def read_rows(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as handle:
        return [row for row in csv.DictReader(handle) if any(v not in (None, "") for v in row.values())]


def parse_ts(value: str) -> int:
    """ISO-8601 or epoch seconds, always returned as UTC epoch seconds."""
    text = str(value).strip()
    if text.isdigit():
        # a thirteen-digit value is milliseconds; nothing here is seconds past 2286
        return int(text) // 1000 if len(text) >= 13 else int(text)
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp())


def parse_date(value: str) -> int:
    """A date-only or slashed date, at 00:00 UTC."""
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%Y/%m/%d"):
        try:
            return int(datetime.strptime(text[:10], fmt).replace(tzinfo=timezone.utc).timestamp())
        except ValueError:
            continue
    raise ValueError(f"unparseable date: {value!r}")


def load_bars(path: Path) -> dict:
    rows = read_rows(path)
    if not rows:
        raise ValueError(f"no bars in {path}")
    out = {"ts": [], "open": [], "high": [], "low": [], "close": [],
           "volume": [], "spread": []}
    for row in rows:
        out["ts"].append(parse_ts(row["ts"]))
        for key in ("open", "high", "low", "close"):
            out[key].append(float(row[key]))
        out["volume"].append(float(row["volume"]) if row.get("volume") else float("nan"))
        out["spread"].append(float(row["spread"]) if row.get("spread") else float("nan"))
    order = np.argsort(out["ts"])
    data = {key: np.asarray(values, dtype=float)[order] for key, values in out.items()}
    data["ts"] = data["ts"].astype(np.int64)
    keep = np.concatenate(([True], np.diff(data["ts"]) > 0))
    return {key: values[keep] for key, values in data.items()}


def load_daily_series(path: Path, value_col: str | None = None,
                      lag_days: int = 1) -> dict:
    """A daily series with the timestamp from which each value is usable."""
    rows = read_rows(path)
    if not rows:
        raise ValueError(f"no rows in {path}")
    columns = list(rows[0].keys())
    date_col = columns[0]
    if value_col is None:
        value_col = "close" if "close" in columns else columns[-1]
    pairs = []
    for row in rows:
        raw_date = row.get("date") or row.get(date_col)
        if raw_date in (None, ""):
            continue
        stamp = parse_date(raw_date)
        if row.get("published_at"):
            available = parse_ts(row["published_at"])
        else:
            available = stamp + lag_days * DAY_SECONDS
        pairs.append((stamp, available, float(row[value_col])))
    pairs.sort()
    return {
        "stamp": np.asarray([p[0] for p in pairs], dtype=np.int64),
        "available": np.asarray([p[1] for p in pairs], dtype=np.int64),
        "value": np.asarray([p[2] for p in pairs], dtype=float),
    }


def as_of(series: dict, bar_ts: np.ndarray) -> np.ndarray:
    """Latest value already published at each bar close (NaN before the first)."""
    available, values = series["available"], series["value"]
    idx = np.searchsorted(available, bar_ts, side="right") - 1
    out = np.full(len(bar_ts), np.nan, dtype=float)
    ok = idx >= 0
    out[ok] = values[idx[ok]]
    return out


def load_events(path: Path) -> dict:
    rows = read_rows(path) if path.is_file() else []
    times, importance = [], []
    for row in rows:
        weight = str(row.get("importance", "")).strip().lower()
        if weight not in {"high", "medium", "low", "1", "2", "3"}:
            continue
        times.append(parse_ts(row["ts"]))
        importance.append(weight)
    order = np.argsort(times)
    return {"ts": np.asarray(times, dtype=np.int64)[order],
            "importance": [importance[i] for i in order]}


def load_engines(path: Path) -> dict:
    """Dense panel of engine forecasts: {model: (ts, forecast_close)} plus origin."""
    rows = read_rows(path) if path.is_file() else []
    by_model: dict[str, dict[int, float]] = {}
    origin: dict[int, float] = {}
    for row in rows:
        model = str(row["model"]).strip()
        stamp = parse_ts(row["ts"])
        by_model.setdefault(model, {})[stamp] = float(row["forecast_close"])
        if row.get("origin_close"):
            origin[stamp] = float(row["origin_close"])
    return {"models": by_model, "origin": origin}


# --------------------------------------------------------------------- features

def trailing_percentile(values: np.ndarray, window: int) -> np.ndarray:
    """Share of the trailing window at or below each value. NaN-safe."""
    out = np.full(len(values), np.nan, dtype=float)
    for i in range(len(values)):
        start = max(0, i - window + 1)
        chunk = values[start:i + 1]
        chunk = chunk[np.isfinite(chunk)]
        if len(chunk) >= max(20, window // 10) and np.isfinite(values[i]):
            out[i] = float(np.count_nonzero(chunk <= values[i])) / len(chunk)
    return out


def release_features(bar_ts: np.ndarray, events: dict) -> tuple[np.ndarray, np.ndarray]:
    """Minutes to the next high-impact print, and whether we are inside its window."""
    minutes = np.full(len(bar_ts), 1440.0, dtype=float)
    inside = np.zeros(len(bar_ts), dtype=float)
    times = events["ts"]
    high = np.asarray([i for i, w in enumerate(events["importance"])
                       if w in {"high", "1"}], dtype=int)
    if len(high) == 0:
        return np.log1p(minutes), inside
    times = times[high]
    for i, stamp in enumerate(bar_ts):
        pos = int(np.searchsorted(times, stamp, side="left"))
        if pos < len(times):
            gap = (times[pos] - stamp) / 60.0
            minutes[i] = min(gap, 1440.0)
            if gap <= RELEASE_WINDOW_MIN:
                inside[i] = 1.0
        if pos > 0 and (stamp - times[pos - 1]) / 60.0 <= RELEASE_WINDOW_MIN:
            inside[i] = 1.0
    return np.log1p(minutes), inside


def build_design(bars: dict, gold: dict | None, silver: dict | None, vix: dict | None,
                 us2y: dict | None, ea2y: dict | None, events: dict,
                 vol_window: int = 30, pct_window: int = 1560) -> dict:
    ts = bars["ts"]
    close = bars["close"]
    n = len(ts)
    log_ret = np.concatenate(([np.nan], np.diff(np.log(close))))

    hours = np.array([datetime.utcfromtimestamp(int(t)).hour for t in ts], dtype=float)
    dows = np.array([datetime.utcfromtimestamp(int(t)).weekday() for t in ts], dtype=float)
    columns = {
        "hour_sin": np.sin(2 * math.pi * hours / 24.0),
        "hour_cos": np.cos(2 * math.pi * hours / 24.0),
        "dow": dows,
        "london_ny": ((hours >= 12) & (hours < 16)).astype(float),
    }

    minutes, inside = release_features(ts, events)
    columns["minutes_to_release"] = minutes
    columns["in_release_window"] = inside

    def prev_return(series):
        """Move over the bar that just closed, which is known at this bar's close."""
        if series is None:
            return np.zeros(n)
        with np.errstate(invalid="ignore", divide="ignore"):
            values = np.log(as_of(series, ts))
        return np.concatenate(([np.nan], np.diff(values)))

    def prev_change(series):
        if series is None:
            return np.zeros(n)
        values = as_of(series, ts)
        return np.concatenate(([np.nan], np.diff(values)))

    columns["gold_ret"] = prev_return(gold)
    columns["silver_ret"] = prev_return(silver)
    columns["vix_chg"] = prev_change(vix)
    us = as_of(us2y, ts) if us2y is not None else np.zeros(n)
    ea = as_of(ea2y, ts) if ea2y is not None else np.zeros(n)
    spread = us - ea
    spread_chg = np.concatenate(([np.nan], np.diff(spread)))
    columns["us2y_chg"] = prev_change(us2y)
    columns["spread_2y_chg"] = spread_chg

    realised = np.full(n, np.nan)
    for i in range(vol_window, n):
        window = log_ret[i - vol_window + 1:i + 1]
        window = window[np.isfinite(window)]
        if len(window) > 2:
            realised[i] = float(np.std(window))
    columns["rvol_pct"] = trailing_percentile(realised, pct_window)

    vix_level = as_of(vix, ts) if vix is not None else np.zeros(n)
    columns["vix_pct"] = trailing_percentile(vix_level, pct_window)
    spread_col = bars.get("spread")
    if spread_col is not None and np.isfinite(spread_col).any():
        columns["spread_pct"] = trailing_percentile(spread_col, pct_window)
    else:
        columns["spread_pct"] = np.full(n, np.nan)
    volume_col = bars.get("volume")
    if volume_col is not None and np.isfinite(volume_col).any():
        columns["volume_pct"] = trailing_percentile(volume_col, pct_window)
    else:
        columns["volume_pct"] = np.full(n, np.nan)

    names = [name for group in FEATURE_GROUPS.values() for name in group]
    dropped = []
    for name in names:
        if not np.isfinite(columns[name]).any():
            # a column the data cannot supply is neutral, not fatal: leaving it NaN
            # would empty every row once the walk-forward filters on finite features
            columns[name] = np.full(n, 0.5 if name.endswith("_pct") else 0.0)
            dropped.append(name)
    matrix = np.column_stack([columns[name] for name in names])
    return {"names": names, "X": matrix, "ts": ts, "log_ret": log_ret,
            "close": close, "spread": spread_col, "dropped": dropped}


# ----------------------------------------------------------------------- models

def _standardise(train: np.ndarray, *others: np.ndarray):
    mean = np.nanmean(train, axis=0)
    std = np.nanstd(train, axis=0)
    std[~np.isfinite(std) | (std < 1e-12)] = 1.0
    out = []
    for block in (train,) + others:
        z = (block - mean) / std
        z = np.where(np.isfinite(z), z, 0.0)
        out.append(z)
    return out


def fit_ridge(X: np.ndarray, y: np.ndarray, lam: float) -> np.ndarray:
    Xb = np.column_stack([np.ones(len(X)), X])
    gram = Xb.T @ Xb
    penalty = lam * np.eye(gram.shape[0])
    penalty[0, 0] = 0.0
    return np.linalg.solve(gram + penalty, Xb.T @ y)


def predict_ridge(weights: np.ndarray, X: np.ndarray) -> np.ndarray:
    return np.column_stack([np.ones(len(X)), X]) @ weights


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def diebold_mariano(err_a: np.ndarray, err_b: np.ndarray, lag: int = 6) -> dict:
    """Squared-error loss differential, HAC variance, HLN small-sample correction."""
    d = err_a ** 2 - err_b ** 2
    d = d[np.isfinite(d)]
    n = len(d)
    if n < 30:
        return {"stat": None, "p_value": None, "n": n}
    mean = float(np.mean(d))
    centred = d - mean
    var = float(np.dot(centred, centred) / n)
    for k in range(1, lag + 1):
        cov = float(np.dot(centred[k:], centred[:-k]) / n)
        var += 2.0 * (1.0 - k / (lag + 1.0)) * cov
    if var <= 0:
        return {"stat": None, "p_value": None, "n": n}
    stat = mean / math.sqrt(var / n)
    stat *= math.sqrt((n + 1 - 2 * lag + lag * (lag - 1) / n) / n)
    p = math.erfc(abs(stat) / math.sqrt(2.0))
    return {"stat": round(stat, 4), "p_value": round(p, 6), "n": n}


# ------------------------------------------------------------------ evaluation

def month_ids(ts: np.ndarray) -> np.ndarray:
    out = []
    for stamp in ts:
        moment = datetime.utcfromtimestamp(int(stamp))
        out.append(moment.year * 12 + moment.month - 1)
    return np.asarray(out, dtype=int)


def walk_forward(ts: np.ndarray, X: np.ndarray, y: np.ndarray, *,
                 train_months: int = 12, lam_grid=(0.1, 1.0, 10.0, 100.0),
                 min_train: int = MIN_TRAIN_BARS) -> np.ndarray:
    """Rolling train, next calendar month test. No row is ever in both."""
    months = month_ids(ts)
    usable = np.isfinite(y) & np.isfinite(X).all(axis=1)
    pred = np.full(len(y), np.nan)
    for month in sorted(set(months.tolist()))[train_months:]:
        train = (months >= month - train_months) & (months < month) & usable
        test = (months == month) & usable
        if train.sum() < min_train or test.sum() == 0:
            continue
        rows = np.where(train)[0]
        cut = max(1, int(len(rows) * 0.8))
        inner_train, inner_valid = rows[:cut], rows[cut:]
        best_lam, best_err = lam_grid[0], None
        if len(inner_valid) >= 30:
            for lam in lam_grid:
                z_train, z_valid = _standardise(X[inner_train], X[inner_valid])
                weights = fit_ridge(z_train, y[inner_train], lam)
                err = float(np.nanmean((predict_ridge(weights, z_valid) - y[inner_valid]) ** 2))
                if best_err is None or err < best_err:
                    best_lam, best_err = lam, err
        z_train, z_test = _standardise(X[train], X[test])
        weights = fit_ridge(z_train, y[train], best_lam)
        pred[test] = predict_ridge(weights, z_test)
    return pred


def engine_arm(bars_ts: np.ndarray, engines: dict | None) -> np.ndarray | None:
    """Equal-weight mean of the engine predicted returns, at each bar."""
    if not engines or not engines["models"]:
        return None
    origin = engines["origin"]
    per_model = []
    for model in sorted(engines["models"]):
        series = engines["models"][model]
        column = np.full(len(bars_ts), np.nan)
        for i, stamp in enumerate(bars_ts):
            forecast = series.get(int(stamp))
            base = origin.get(int(stamp))
            if forecast is not None and base:
                column[i] = forecast / base - 1.0
        per_model.append(column)
    panel = np.column_stack(per_model)
    complete = np.isfinite(panel).all(axis=1)
    out = np.full(len(bars_ts), np.nan)
    out[complete] = panel[complete].mean(axis=1)
    return out


def score(pred: np.ndarray, ret: np.ndarray, cost_bps: float, stride: int = 1) -> dict:
    """Each evaluated origin is one bet, held to the horizon and charged once."""
    mask = np.isfinite(pred) & np.isfinite(ret)
    if stride > 1:
        mask &= (np.arange(len(pred)) % stride == 0)
    n = int(mask.sum())
    if n == 0:
        return {"bars": 0}
    p, r = pred[mask], ret[mask]
    directional = np.abs(r) > 1e-12
    hits = int(np.count_nonzero(np.sign(p[directional]) == np.sign(r[directional])))
    total = int(directional.sum())
    low, high = wilson(hits, total)
    sse = float(np.sum((p - r) ** 2))
    sse_rw = float(np.sum(r ** 2))
    positions = np.sign(p)
    net = positions * r - cost_bps / 10000.0
    return {
        "bars": n,
        "directional_bars": total,
        "accuracy_pct": round(100.0 * hits / total, 3) if total else None,
        "accuracy_ci95": [round(100 * low, 3), round(100 * high, 3)],
        "oos_r2_vs_random_walk": round(1.0 - sse / sse_rw, 6) if sse_rw > 0 else None,
        "mae": round(float(np.mean(np.abs(p - r))), 9),
        "net_bps_after_cost": round(float(net.sum()) * 10000.0, 3),
        "bets": total,
        "stride": stride,
        "sse": sse,
    }


def _ranks(values: np.ndarray) -> np.ndarray:
    order = np.argsort(values)
    ranks = np.empty(len(values), dtype=float)
    ranks[order] = np.arange(len(values), dtype=float)
    return ranks


def score_magnitude(pred: np.ndarray, target: np.ndarray) -> dict:
    """Does the model beat a constant at predicting how far price moves?

    Direction and magnitude are different questions: a short sample can answer the
    second one, because volatility effects are far larger than directional ones.
    """
    mask = np.isfinite(pred) & np.isfinite(target)
    n = int(mask.sum())
    if n < 30:
        return {"bars": n}
    p, t = pred[mask], target[mask]
    sse = float(np.sum((p - t) ** 2))
    sst = float(np.sum((t - t.mean()) ** 2))
    ic = float(np.corrcoef(_ranks(p), _ranks(t))[0, 1]) if np.std(p) > 0 else 0.0
    t_stat = ic * math.sqrt((n - 2) / max(1e-12, 1 - ic * ic)) if abs(ic) < 1 else 0.0
    return {
        "bars": n,
        "rank_ic": round(ic, 4),
        "rank_ic_t": round(t_stat, 3),
        "r2_vs_constant": round(1.0 - sse / sst, 6) if sst > 0 else None,
        "mae": round(float(np.mean(np.abs(p - t))), 6),
    }


def shift_columns(X: np.ndarray, names: list[str], shift: int) -> np.ndarray:
    """Move the non-time features by `shift` bars, holding the time block still."""
    keep = set(FEATURE_GROUPS["time"])
    out = X.copy()
    for j, name in enumerate(names):
        if name in keep:
            continue
        column = X[:, j]
        moved = np.full(len(column), np.nan)
        if shift > 0:
            moved[shift:] = column[:-shift]
        elif shift < 0:
            moved[:shift] = column[-shift:]
        else:
            moved = column.copy()
        out[:, j] = moved
    return out


FRAME_SECONDS = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "4h": 14400}


def normalise_frame(value: str | None) -> str:
    """H4, 4h and 4H are the same frame; the panel may use any of them."""
    text = str(value or "").strip().lower()
    if len(text) >= 2 and text[0] in "hmd" and text[1:].isdigit():
        return text[1:] + text[0]
    return text


def series_matches(row_series: str | None, wanted: str | None, frame: str | None) -> bool:
    """The panel names a series either EURUSD or EURUSD_4h; both mean the same row set."""
    if wanted is None:
        return True
    current = str(row_series or "").strip().upper()
    target = wanted.strip().upper()
    return current == target or current == f"{target}_{normalise_frame(frame)}".upper()


def load_panel(path: Path, series: str | None = None, frame: str | None = None) -> dict:
    """The bench panel: one row per series and origin bar, wide over engines."""
    rows = read_rows(path)
    if not rows:
        raise ValueError(f"no panel rows in {path}")
    header = list(rows[0].keys())
    engines = [name[:-len("_forecast")] for name in header if name.endswith("_forecast")]
    keep = [row for row in rows
            if series_matches(row.get("series"), series, frame)
            and (frame is None or normalise_frame(row.get("frame")) == normalise_frame(frame))]
    if not keep:
        raise ValueError(f"panel holds no rows for series={series} frame={frame}")
    keep.sort(key=lambda row: parse_ts(row["origin_ts"]))
    ts = np.asarray([parse_ts(row["origin_ts"]) for row in keep], dtype=np.int64)
    origin = np.asarray([float(row["origin_close"]) for row in keep], dtype=float)
    done = np.asarray([int(float(row.get("has_outcome") or 0)) for row in keep])
    actual = np.asarray([float(row["actual_close"]) if row.get("actual_close") not in (None, "")
                         else np.nan for row in keep], dtype=float)
    with np.errstate(invalid="ignore", divide="ignore"):
        ret = np.where(done == 1, actual / origin - 1.0, np.nan)
    panel = {}
    for name in engines:
        column = np.asarray([float(row[f"{name}_forecast"]) if row.get(f"{name}_forecast") not in (None, "")
                             else np.nan for row in keep], dtype=float)
        panel[name] = column / origin - 1.0
    def optional(column_name):
        if column_name not in header:
            return None
        values = [float(row[column_name]) if row.get(column_name) not in (None, "") else np.nan
                  for row in keep]
        return np.asarray(values, dtype=float)

    return {"ts": ts, "close": origin, "ret": ret, "engines": panel,
            "done": done, "series": series, "frame": frame,
            "spread": optional("origin_spread"), "volume": optional("origin_volume")}


def panel_engine_arm(panel: dict) -> tuple[np.ndarray | None, list[str]]:
    """Equal-weight mean over the engines that actually carry values."""
    usable = [name for name, column in panel["engines"].items() if np.isfinite(column).any()]
    if not usable:
        return None, []
    matrix = np.column_stack([panel["engines"][name] for name in usable])
    complete = np.isfinite(matrix).all(axis=1)
    out = np.full(len(matrix), np.nan)
    out[complete] = matrix[complete].mean(axis=1)
    return out, usable


def panel_series(panel: dict, frame: str) -> dict:
    """A cross-asset series from the panel, usable only once its bar has closed."""
    step = FRAME_SECONDS.get(frame, 14400)
    return {"stamp": panel["ts"], "available": panel["ts"] + step, "value": panel["close"]}


def run_pipeline(data_dir: Path, cost_bps: float = 1.2, *, panel_path: Path | None = None,
                 series: str | None = None, frame: str | None = None,
                 cross_series: list[str] | None = None, stride: int | None = None,
                 train_months: int = 12, keep_bets: bool = False,
                 target_mode: str = "direction", events_path: Path | None = None) -> dict:
    vix = load_daily_series(data_dir / "vix.csv") if (data_dir / "vix.csv").is_file() else None
    us2y = load_daily_series(data_dir / "us2y.csv") if (data_dir / "us2y.csv").is_file() else None
    ea2y = load_daily_series(data_dir / "ea2y.csv") if (data_dir / "ea2y.csv").is_file() else None
    events = load_events(events_path if events_path is not None else data_dir / "events.csv")

    if panel_path is not None:
        panel = load_panel(panel_path, series, frame)
        flat = panel["close"]
        bars = {"ts": panel["ts"], "open": flat, "high": flat, "low": flat, "close": flat,
                "spread": panel["spread"] if panel["spread"] is not None
                else np.full(len(flat), np.nan),
                "volume": panel["volume"] if panel["volume"] is not None
                else np.full(len(flat), np.nan)}
        gold = silver = None
        for name in (cross_series or []):
            try:
                other = load_panel(panel_path, name, frame)
            except ValueError:
                continue
            block = panel_series(other, frame or "4h")
            if name.upper().startswith("XAU"):
                gold = block
            elif name.upper().startswith("XAG"):
                silver = block
        design = build_design(bars, gold, silver, vix, us2y, ea2y, events)
        target = panel["ret"]
        engine_pred, engine_names = panel_engine_arm(panel)
        with np.errstate(invalid="ignore"):
            engine_complete = int(np.count_nonzero(
                np.isfinite(np.column_stack([panel["engines"][n] for n in engine_names])).all(axis=1))) \
                if engine_names else 0
        # the bench panel forecasts the close three candles after the origin bar
        stride = stride or PANEL_HORIZON_BARS
        mode = f"panel {series} {frame}"
    else:
        bars = load_bars(data_dir / "bars.csv")
        design = build_design(bars, load_daily_or_bars(data_dir / "gold.csv"),
                              load_daily_or_bars(data_dir / "silver.csv"),
                              vix, us2y, ea2y, events)
        target = np.expm1(np.concatenate((design["log_ret"][1:], [np.nan])))
        engines = load_engines(data_dir / "engines.csv")
        engine_pred = engine_arm(design["ts"], engines)
        engine_names = sorted(engines["models"]) if engines["models"] else []
        stride = stride or 1
        engine_complete = int(np.count_nonzero(np.isfinite(engine_pred))) if engine_pred is not None else 0
        mode = "csv bars"

    X, ts, names = design["X"], design["ts"], design["names"]
    magnitude = target_mode == "magnitude"
    own = [i for i, name in enumerate(names) if name in OWN_FEATURES]
    if magnitude:
        with np.errstate(invalid="ignore", divide="ignore"):
            target = np.log(np.abs(target) + 1e-9)
    external_idx = [i for i, name in enumerate(names) if name not in OWN_FEATURES]
    external_pred = walk_forward(ts, X[:, external_idx], target, train_months=train_months)
    if magnitude:
        magnitude_arms = {
            "A_equal_weight_engines": score_magnitude(engine_pred, target) if engine_pred is not None else {"bars": 0},
            "P_own_only": score_magnitude(
                walk_forward(ts, X[:, own], target, train_months=train_months), target),
            "C_external_only": score_magnitude(external_pred, target),
        }
        if engine_pred is not None:
            combined = np.column_stack([engine_pred, X])
            magnitude_arms["D_both"] = score_magnitude(
                walk_forward(ts, combined, target, train_months=train_months), target)
        # which group carries it: drop one group at a time from the external block
        ablation = {}
        for group, members in FEATURE_GROUPS.items():
            drop = {names.index(name) for name in members if name in names}
            keep_external = [i for i in external_idx if i not in drop]
            if keep_external and keep_external != external_idx:
                ablation[f"external_without_{group}"] = score_magnitude(
                    walk_forward(ts, X[:, keep_external], target, train_months=train_months), target)
            keep_all = [i for i in range(len(names)) if i not in drop]
            if engine_pred is not None and keep_all and len(keep_all) != len(names):
                block = np.column_stack([engine_pred, X[:, keep_all]])
                ablation[f"full_without_{group}"] = score_magnitude(
                    walk_forward(ts, block, target, train_months=train_months), target)
        return {
            "mode": f"{mode} magnitude",
            "engines_used": engine_names,
            "engine_complete_rows": engine_complete,
            "train_months": train_months,
            "bars": int(len(ts)),
            "first_bar": datetime.utcfromtimestamp(int(ts[0])).isoformat() + "Z",
            "last_bar": datetime.utcfromtimestamp(int(ts[-1])).isoformat() + "Z",
            "feature_groups": FEATURE_GROUPS,
            "features_dropped": design.get("dropped", []),
            "arms": magnitude_arms,
            "ablation": ablation,
            "shift_test": {},
            "verdict": _magnitude_verdict(magnitude_arms),
        }
    arms = {"C_external_only": score(external_pred, target, cost_bps, stride),
            "P_own_only": score(walk_forward(ts, X[:, own], target, train_months=train_months),
                                target, cost_bps, stride)}
    if engine_pred is not None:
        arms["A_equal_weight_engines"] = score(engine_pred, target, cost_bps, stride)
        arms["B_engines_only_ridge"] = score(
            walk_forward(ts, engine_pred.reshape(-1, 1), target, train_months=train_months),
            target, cost_bps, stride)
        combined = np.column_stack([engine_pred, X])
        combined_pred = walk_forward(ts, combined, target, train_months=train_months)
        arms["D_both"] = score(combined_pred, target, cost_bps, stride)
    else:
        arms["A_equal_weight_engines"] = {"bars": 0, "note": "engine panel missing"}
        arms["B_engines_only_ridge"] = {"bars": 0, "note": "engine panel missing"}
        arms["D_both"] = {"bars": 0, "note": "engine panel missing"}

    shifted = {}
    for label, step in (("plus_1_day", 6), ("minus_1_day", -6)):
        moved = walk_forward(ts, shift_columns(X, names, step), target, train_months=train_months)
        shifted[label] = score(moved, target, cost_bps, stride)

    bets = {}
    if keep_bets:
        bets = {"ts": ts, "ret": target, "A": engine_pred, "D": locals().get("combined_pred")}

    return {
        "mode": mode,
        "bets": bets,
        "engines_used": engine_names,
        "engine_complete_rows": engine_complete,
        "train_months": train_months,
        "stride": stride,
        "bars": int(len(ts)),
        "first_bar": datetime.utcfromtimestamp(int(ts[0])).isoformat() + "Z",
        "last_bar": datetime.utcfromtimestamp(int(ts[-1])).isoformat() + "Z",
        "cost_bps_round_trip": cost_bps,
        "feature_groups": FEATURE_GROUPS,
        "features_dropped": design.get("dropped", []),
        "events_file": str(events_path) if events_path else str(data_dir / "events.csv"),
        "events_loaded": int(len(events["ts"])),
        "arms": arms,
        "shift_test": shifted,
        "verdict": _verdict(arms, shifted),
    }


def pool_bets(reports: list[dict]) -> dict:
    """Pool per-bet outcomes across series and score them as one sample.

    Series on the same calendar day share shocks, so the pooled interval is
    optimistic; it is reported with that caveat rather than silently corrected.
    """
    preds, rets = [], []
    for report in reports:
        bets = report.get("bets") or {}
        if not bets.get("ts") is not None or bets.get("A") is None or bets.get("D") is None:
            continue
        preds.append(bets["D"])
        rets.append(bets["ret"])
    if not preds:
        return {"bars": 0, "note": "no series carried both arms"}
    pred = np.concatenate(preds)
    ret = np.concatenate(rets)
    return score(pred, ret, 0.0, 1)


def _magnitude_verdict(arms: dict) -> dict:
    """External information has to beat what the bars already say, not beat zero."""
    d = arms.get("D_both", {})
    p = arms.get("P_own_only", {})
    ic, t_stat = d.get("rank_ic"), d.get("rank_ic_t")
    own_ic = p.get("rank_ic")
    if d.get("bars", 0) < MIN_BETS:
        return {"decision": "insufficient_sample", "evaluated_bets": d.get("bars", 0),
                "needed": MIN_BETS, "reason": "not enough bets to rank anything"}
    gain = round(ic - own_ic, 4) if (ic is not None and own_ic is not None) else None
    passes = (ic is not None and t_stat is not None and own_ic is not None
              and ic > 0.02 and t_stat > 2.0 and gain > 0.01)
    note = None
    if not passes and ic is not None and ic > 0.05:
        note = ("magnitude is predictable, but the price-only arm predicts it as well or "
                "better: the information was already in the bars")
    return {
        "decision": "wire_in" if passes else "keep_in_research",
        "rank_ic": ic,
        "rank_ic_t": t_stat,
        "price_only_rank_ic": own_ic,
        "gain_over_price_only": gain,
        "note": note,
        "bar": ("rank IC above 0.02, t above 2.0, and at least 0.01 above the "
                "price-only arm on the held-out bets"),
    }


def _verdict(arms: dict, shifted: dict) -> dict:
    """The bar was fixed before the run: D must beat A and survive the shift."""
    a = arms.get("A_equal_weight_engines", {}).get("accuracy_pct")
    d = arms.get("D_both", {}).get("accuracy_pct")
    c = arms.get("C_external_only", {}).get("accuracy_pct")
    moved = shifted.get("plus_1_day", {}).get("accuracy_pct")
    if arms.get("A_equal_weight_engines", {}).get("note"):
        return {"decision": "inconclusive", "reason": "engine panel missing, D cannot be judged against A"}
    bets = arms.get("D_both", {}).get("bars", 0)
    if bets < MIN_BETS:
        return {"decision": "insufficient_sample", "evaluated_bets": bets, "needed": MIN_BETS,
                "reason": (f"{bets} non-overlapping bets cannot separate a 1.5-point gain from "
                           f"noise; {MIN_BETS} is the floor")}
    if d is None or a is None:
        return {"decision": "inconclusive", "reason": "engine arm missing, D cannot be judged against A"}
    gain = round(d - a, 3)
    survives = moved is not None and (d - moved) >= 1.0
    # a 1.5-point gain is inside the noise band of a small sample, so the lower
    # bound of D's interval has to clear 50% as well
    lower = arms.get("D_both", {}).get("accuracy_ci95", [0.0, 0.0])[0]
    significant = lower > 50.0
    own = arms.get("P_own_only", {}).get("accuracy_pct")
    beats_own = own is None or d > own
    passes = gain >= 1.5 and survives and significant and beats_own
    return {
        "decision": "wire_in" if passes else "keep_in_research",
        "d_minus_a_points": gain,
        "c_minus_a_points": round(c - a, 3) if c is not None else None,
        "survives_plus_1_day_shift": survives,
        "d_lower_bound_clears_50": significant,
        "d_minus_own_points": round(d - own, 3) if own is not None else None,
        "bar": ("D beats A by >=1.5 points, beats the price-only arm, D's 95% lower "
                "bound clears 50%, and the +1 day shift removes at least 1 point"),
    }


def load_daily_or_bars(path: Path) -> dict | None:
    """Gold and silver arrive as bars (ts,close) or as a daily series."""
    if not path.is_file():
        return None
    rows = read_rows(path)
    if not rows:
        return None
    if "ts" in rows[0]:
        ts = np.asarray([parse_ts(row["ts"]) for row in rows], dtype=np.int64)
        values = np.asarray([float(row["close"]) for row in rows], dtype=float)
        order = np.argsort(ts)
        return {"stamp": ts[order], "available": ts[order], "value": values[order]}
    return load_daily_series(path)


# ------------------------------------------------------------------------- cli

def _print_report(report: dict) -> None:
    print(f"bars {report['bars']}  {report['first_bar'][:10]} -> {report['last_bar'][:10]}"
          f"  cost {report['cost_bps_round_trip']} bps round trip")
    print(f"{'arm':28s} {'bars':>6s} {'acc%':>7s} {'95% CI':>16s} {'R2 vs RW':>10s} {'net bps':>9s}")
    for name, values in report["arms"].items():
        if not values.get("bars"):
            print(f"{name:28s} {'-':>6s}  {values.get('note', 'no data')}")
            continue
        ci = values["accuracy_ci95"]
        accuracy = values.get("accuracy_pct")
        r2 = values.get("oos_r2_vs_random_walk")
        net = values.get("net_bps_after_cost")
        print(f"{name:28s} {values['bars']:6d} "
              f"{accuracy if accuracy is None else round(accuracy, 2)!s:>7s} "
              f"{ci[0]:7.2f}-{ci[1]:6.2f} "
              f"{r2 if r2 is None else round(r2, 4)!s:>10s} "
              f"{net if net is None else round(net, 1)!s:>9s}")
    for label, values in report["shift_test"].items():
        if values.get("bars"):
            print(f"  shift {label:20s} acc {values['accuracy_pct']:.2f}%")
    verdict = report["verdict"]
    if verdict["decision"] == "insufficient_sample":
        print(f"verdict: insufficient_sample - {verdict['reason']}")
        return
    print(f"verdict: {verdict['decision']}  D-A {verdict.get('d_minus_a_points')} pts"
          f"  survives shift: {verdict.get('survives_plus_1_day_shift')}")


def _self_test(seed: int = 7, bars: int = 3000, signal: float = 0.25) -> int:
    """Synthetic world with a known signal in one feature and useless engines.

    The harness must find the signal, and the +1 day shift must destroy it.
    """
    import tempfile

    rng = np.random.default_rng(seed)
    start = int(datetime(2019, 1, 1, tzinfo=timezone.utc).timestamp())
    step = 4 * 3600
    ts = np.arange(start, start + bars * step, step, dtype=np.int64)
    sigma = 0.0015
    latent = rng.normal(size=bars)
    log_ret = np.zeros(bars)
    log_ret[1:] = signal * latent[:-1] * sigma + rng.normal(size=bars - 1) * sigma
    close = 1.10 * np.exp(np.cumsum(log_ret))
    gold = 2000.0 * np.exp(np.cumsum(latent * 0.002))
    vix = 15.0 + np.cumsum(rng.normal(scale=0.3, size=bars))

    with tempfile.TemporaryDirectory() as tmp:
        data = Path(tmp)
        with (data / "bars.csv").open("w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["ts", "open", "high", "low", "close", "spread"])
            for i, stamp in enumerate(ts):
                writer.writerow([int(stamp), close[i], close[i], close[i], close[i], 0.8])
        with (data / "gold.csv").open("w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["ts", "close"])
            for i, stamp in enumerate(ts):
                writer.writerow([int(stamp), round(float(gold[i]), 6)])
        with (data / "vix.csv").open("w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["date", "close"])
            for day in range(0, bars // 6):
                moment = datetime.utcfromtimestamp(int(ts[day * 6]))
                writer.writerow([moment.strftime("%Y-%m-%d"), round(float(vix[day * 6]), 4)])
        with (data / "events.csv").open("w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["ts", "currency", "importance", "name"])
            for day in range(0, bars // 6, 20):
                moment = datetime.utcfromtimestamp(int(ts[day * 6]))
                writer.writerow([moment.strftime("%Y-%m-%dT13:30:00Z"), "USD", "high", "synthetic"])
        with (data / "engines.csv").open("w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["ts", "model", "forecast_close", "origin_close"])
            for i, stamp in enumerate(ts):
                for model in range(8):
                    drift = float(rng.normal(scale=sigma))
                    writer.writerow([int(stamp), f"engine_{model}",
                                     round(float(close[i] * math.exp(drift)), 6),
                                     round(float(close[i]), 6)])
        report = run_pipeline(data)

    arms = report["arms"]
    a = arms["A_equal_weight_engines"]["accuracy_pct"]
    c = arms["C_external_only"]["accuracy_pct"]
    d = arms["D_both"]["accuracy_pct"]
    shifted = report["shift_test"]["plus_1_day"]["accuracy_pct"]
    print(json.dumps({"A": a, "C": c, "D": d, "C_shifted": shifted}, indent=2))
    failures = []
    if signal > 0:
        if c - a < 1.5:
            failures.append(f"external arm did not find the planted signal (C {c} vs A {a})")
        if d - a < 1.0:
            failures.append(f"combined arm did not improve on engines (D {d} vs A {a})")
        if c - shifted < 1.0:
            failures.append(f"+1 day shift did not remove the gain (C {c} vs shifted {shifted})")
    else:
        if abs(c - 50.0) > 3.0:
            failures.append(f"null world produced a false signal (C {c})")
        if report["verdict"]["decision"] != "keep_in_research":
            failures.append("null world passed the wire-in bar")
    if failures:
        for item in failures:
            print("FAIL:", item)
        return 1
    print("self-test passed:", "signal found and shift removed it" if signal > 0
          else "null world rejected, no false positive")
    return 0


def _panel_self_test(bars: int = 4500, seed: int = 5) -> int:
    """Check the loader against the bench panel shape, including an empty engine."""
    import tempfile

    rng = np.random.default_rng(seed)
    start = int(datetime(2021, 1, 4, tzinfo=timezone.utc).timestamp())
    step = 4 * 3600
    ts = np.arange(start, start + bars * step, step, dtype=np.int64)
    horizon = 3
    eurusd = 1.10 * np.exp(np.cumsum(rng.normal(scale=0.0015, size=bars)))
    gold = 2000.0 * np.exp(np.cumsum(rng.normal(scale=0.002, size=bars)))
    engines = [f"engine_{i}" for i in range(6)] + ["kronos_mini"]

    with tempfile.TemporaryDirectory() as tmp:
        data = Path(tmp) / "x1"
        data.mkdir()
        panel_path = Path(tmp) / "panel.csv"
        header = (["series", "frame", "origin_ts", "origin_iso", "origin_close",
                   "target_ts", "target_iso", "actual_close", "has_outcome"]
                  + [f"{name}_forecast" for name in engines]
                  + [f"{name}_abs_err" for name in engines])
        rows = []
        for label, path in (("EURUSD", eurusd), ("XAUUSD", gold)):
            for i in range(bars):
                outcome = i + horizon < bars
                row = [label, "4h", int(ts[i]), "", round(float(path[i]), 6),
                       int(ts[min(i + horizon, bars - 1)]), "",
                       round(float(path[min(i + horizon, bars - 1)]), 6) if outcome else "",
                       1 if outcome else 0]
                forecasts = []
                for name in engines:
                    if name == "kronos_mini":
                        forecasts.append("")
                    else:
                        forecasts.append(round(float(path[i] * math.exp(rng.normal(scale=0.0015))), 6))
                row += forecasts
                row += ["" if f == "" else 0.0 for f in forecasts]
                rows.append(row)
        with panel_path.open("w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(header)
            writer.writerows(rows)
        for name, values in (("vix.csv", None), ("us2y.csv", None), ("ea2y.csv", None)):
            with (data / name).open("w", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["date", "close"])
                for day in range(bars // 6):
                    moment = datetime.utcfromtimestamp(int(ts[day * 6]))
                    writer.writerow([moment.strftime("%Y-%m-%d"), 20.0 + float(rng.normal())])
        with (data / "events.csv").open("w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["ts", "currency", "importance", "name"])
            for day in range(0, bars // 6, 20):
                moment = datetime.utcfromtimestamp(int(ts[day * 6]))
                writer.writerow([moment.strftime("%Y-%m-%dT13:30:00Z"), "USD", "high", "synthetic"])
        report = run_pipeline(data, panel_path=panel_path, series="EURUSD", frame="4h",
                              cross_series=["XAUUSD", "XAGUSD"])

    failures = []
    if len(report["engines_used"]) != 6:
        failures.append(f"expected six usable engines, got {report['engines_used']}")
    if report["stride"] != horizon:
        failures.append(f"stride should default to the horizon, got {report['stride']}")
    accuracy = report["arms"]["C_external_only"].get("accuracy_pct")
    if accuracy is None or abs(accuracy - 50.0) > 4.0:
        failures.append(f"null panel produced a signal: {accuracy}")
    if report["verdict"]["decision"] == "wire_in":
        failures.append("null panel passed the wire-in bar")
    print(json.dumps({"engines_used": len(report["engines_used"]),
                      "C": accuracy, "stride": report["stride"],
                      "A": report["arms"]["A_equal_weight_engines"].get("accuracy_pct")}, indent=2))
    if failures:
        for item in failures:
            print("FAIL:", item)
        return 1
    print("panel self-test passed: shape read, empty engine dropped, no false positive")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path(__file__).resolve().parent / "data" / "x1")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--cost-bps", type=float, default=1.2)
    parser.add_argument("--panel", type=Path, default=None,
                        help="bench panel CSV; takes precedence over bars.csv")
    parser.add_argument("--series", default="EURUSD")
    parser.add_argument("--frame", default="4h")
    parser.add_argument("--cross-series", default="XAUUSD,XAGUSD")
    parser.add_argument("--stride", type=int, default=None)
    parser.add_argument("--train-months", type=int, default=12)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return (_self_test() or _self_test(seed=11, signal=0.0)
                or _panel_self_test())
    report = run_pipeline(
        args.data, cost_bps=args.cost_bps, panel_path=args.panel,
        series=args.series if args.panel else None,
        frame=args.frame if args.panel else None,
        cross_series=[s.strip() for s in args.cross_series.split(",") if s.strip()],
        stride=args.stride, train_months=args.train_months)
    _print_report(report)
    if args.out:
        args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
