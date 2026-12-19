"""The Alpha158 factor definitions, computed causally, and tested for added information.

Alpha158 is Qlib's reference factor set: nine candlestick-shape terms, four
price-to-close terms, five volume terms, and twenty-nine rolling statistics at
five windows. The definitions here follow the published expressions, with two
choices written down rather than hidden:

* VWAP is ``(open + high + low + close) / 4``;
* the rolling block is evaluated at windows 5, 10, 20, 30 and 60, and every
  statistic is expressed relative to the current close (or current volume) so
  the factor is scale free.

`factor_names` reports exactly what was computed; the count is whatever the
expressions produce, not a claim of parity with Qlib's column count.

Nothing here looks forward. Every rolling window ends at the bar being
described, which `causality_check` verifies by recomputing the matrix on a
truncated history and comparing the row for the last bar. A factor set that
fails that check cannot be used at all, because its values at bar t would have
been different at the time t was live.

`information_test` asks the only question that matters for adopting them: does
any of this carry information the indicators the strategy engine already reads
do not? Two comparisons, both out of sample in time: a ridge model on the
existing indicators against the same model with the factors added, and each
factor's own rank correlation with the next bar's return. With 163 candidates, a
single factor needs a t-statistic well past three before it is worth a second
look, and the multiple-testing threshold is reported next to the best result.
"""
from __future__ import annotations

import math

WINDOWS = (5, 10, 20, 30, 60)


def _arrays(bars):
    import numpy as np
    return {
        "open": np.array([bar["open"] for bar in bars], dtype=float),
        "high": np.array([bar["high"] for bar in bars], dtype=float),
        "low": np.array([bar["low"] for bar in bars], dtype=float),
        "close": np.array([bar["close"] for bar in bars], dtype=float),
        "volume": np.array([bar.get("volume", 0.0) or 0.0 for bar in bars], dtype=float),
    }


def _shift(values, steps=1):
    import numpy as np
    out = np.full_like(values, np.nan)
    if steps < len(values):
        out[steps:] = values[:-steps]
    return out


def _windowed(values, window):
    import numpy as np
    if len(values) < window:
        return None
    return np.lib.stride_tricks.sliding_window_view(values, window)


def _roll_mean(values, window):
    import numpy as np
    import numpy as np
    view = _windowed(values, window)
    out = np.full(len(values), np.nan)
    if view is not None:
        out[window - 1:] = view.mean(axis=1)
    return out


def _roll_std(values, window):
    import numpy as np
    view = _windowed(values, window)
    out = np.full(len(values), np.nan)
    if view is not None:
        out[window - 1:] = view.std(axis=1)
    return out


def _roll_sum(values, window):
    import numpy as np
    view = _windowed(values, window)
    out = np.full(len(values), np.nan)
    if view is not None:
        out[window - 1:] = view.sum(axis=1)
    return out


def _roll_max(values, window):
    import numpy as np
    view = _windowed(values, window)
    out = np.full(len(values), np.nan)
    if view is not None:
        out[window - 1:] = view.max(axis=1)
    return out


def _roll_min(values, window):
    import numpy as np
    view = _windowed(values, window)
    out = np.full(len(values), np.nan)
    if view is not None:
        out[window - 1:] = view.min(axis=1)
    return out


def _roll_quantile(values, window, quantile):
    import numpy as np
    view = _windowed(values, window)
    out = np.full(len(values), np.nan)
    if view is not None:
        out[window - 1:] = np.quantile(view, quantile, axis=1)
    return out


def _roll_rank(values, window):
    """Share of the window's values below the current one."""
    import numpy as np
    view = _windowed(values, window)
    out = np.full(len(values), np.nan)
    if view is not None:
        last = view[:, -1][:, None]
        out[window - 1:] = (view < last).mean(axis=1)
    return out


def _roll_argmax(values, window):
    import numpy as np
    view = _windowed(values, window)
    out = np.full(len(values), np.nan)
    if view is not None:
        out[window - 1:] = view.argmax(axis=1) / float(window)
    return out


def _roll_argmin(values, window):
    import numpy as np
    view = _windowed(values, window)
    out = np.full(len(values), np.nan)
    if view is not None:
        out[window - 1:] = view.argmin(axis=1) / float(window)
    return out


def _roll_corr(left, right, window):
    import numpy as np
    out = np.full(len(left), np.nan)
    if len(left) < window:
        return out
    a = _windowed(left, window)
    b = _windowed(right, window)
    a = a - a.mean(axis=1, keepdims=True)
    b = b - b.mean(axis=1, keepdims=True)
    numerator = (a * b).sum(axis=1)
    denominator = np.sqrt((a * a).sum(axis=1) * (b * b).sum(axis=1))
    with np.errstate(divide="ignore", invalid="ignore"):
        out[window - 1:] = np.where(denominator > 0, numerator / denominator, 0.0)
    return out


def _roll_regression(values, window):
    """Slope, R² and residual of `values` on time inside each window."""
    import numpy as np
    out_slope = np.full(len(values), np.nan)
    out_rsq = np.full(len(values), np.nan)
    out_resi = np.full(len(values), np.nan)
    view = _windowed(values, window)
    if view is None:
        return out_slope, out_rsq, out_resi
    x = np.arange(window, dtype=float)
    x_centered = x - x.mean()
    denominator = (x_centered ** 2).sum()
    y_centered = view - view.mean(axis=1, keepdims=True)
    slope = (y_centered * x_centered).sum(axis=1) / denominator
    fitted = view.mean(axis=1)[:, None] + slope[:, None] * x_centered[None, :]
    residual = view - fitted
    ss_res = (residual ** 2).sum(axis=1)
    ss_tot = (y_centered ** 2).sum(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        rsq = np.where(ss_tot > 0, 1.0 - ss_res / ss_tot, 0.0)
    out_slope[window - 1:] = slope
    out_rsq[window - 1:] = rsq
    out_resi[window - 1:] = residual[:, -1]
    return out_slope, out_rsq, out_resi


def factor_matrix(bars):
    """Return ``(names, matrix)``; matrix rows are bars, columns are factors."""
    import numpy as np
    data = _arrays(bars)
    o, h, l, c, v = (data["open"], data["high"], data["low"],
                     data["close"], data["volume"])
    eps = 1e-12
    vwap = (o + h + l + c) / 4.0
    names = []
    columns = []

    def add(name, values):
        names.append(name)
        columns.append(np.asarray(values, dtype=float))

    # Candlestick shape (9).
    add("KMID", (c - o) / (o + eps))
    add("KLEN", (h - l) / (o + eps))
    add("KMID2", (c - o) / (h - l + eps))
    add("KUP", (h - np.maximum(o, c)) / (o + eps))
    add("KUP2", (h - np.maximum(o, c)) / (h - l + eps))
    add("KLOW", (np.minimum(o, c) - l) / (o + eps))
    add("KLOW2", (np.minimum(o, c) - l) / (h - l + eps))
    add("KSFT", (2 * c - h - l) / (o + eps))
    add("KSFT2", (2 * c - h - l) / (h - l + eps))

    # Price relative to close (4).
    add("OPEN0", o / (c + eps) - 1.0)
    add("HIGH0", h / (c + eps) - 1.0)
    add("LOW0", l / (c + eps) - 1.0)
    add("VWAP0", vwap / (c + eps) - 1.0)

    # Volume (5).
    log_volume = np.log(v + 1.0)
    add("VOLUME0", log_volume)
    for window in WINDOWS[:4]:
        add("VOLUME%d" % (WINDOWS[:4].index(window) + 1),
            log_volume - np.log(_roll_mean(v, window) + 1.0))

    # Rolling block (29 statistics at each window).
    previous_close = _shift(c, 1)
    bar_return = c / (previous_close + eps) - 1.0
    volume_delta = v - _shift(v, 1)
    log_volume_delta = log_volume - _shift(log_volume, 1)
    for window in WINDOWS:
        suffix = str(window)
        add("ROC" + suffix, c / (_shift(c, window) + eps) - 1.0)
        add("MA" + suffix, _roll_mean(c, window) / (c + eps))
        add("STD" + suffix, _roll_std(c, window) / (c + eps))
        slope, rsq, resi = _roll_regression(c, window)
        add("BETA" + suffix, slope / (c + eps))
        add("RSQR" + suffix, rsq)
        add("RESI" + suffix, resi / (c + eps))
        add("MAX" + suffix, _roll_max(h, window) / (c + eps))
        add("MIN" + suffix, _roll_min(l, window) / (c + eps))
        add("QTLU" + suffix, _roll_quantile(c, window, 0.8) / (c + eps))
        add("QTLD" + suffix, _roll_quantile(c, window, 0.2) / (c + eps))
        add("RANK" + suffix, _roll_rank(c, window))
        high_max = _roll_max(h, window)
        low_min = _roll_min(l, window)
        add("RSV" + suffix, (c - low_min) / (high_max - low_min + eps))
        add("IMAX" + suffix, _roll_argmax(h, window))
        add("IMIN" + suffix, _roll_argmin(l, window))
        add("IMXD" + suffix, _roll_argmax(h, window) - _roll_argmin(l, window))
        add("CORR" + suffix, _roll_corr(c, log_volume, window))
        add("CORD" + suffix, _roll_corr(bar_return, log_volume_delta, window))
        up = (c > previous_close).astype(float)
        down = (c < previous_close).astype(float)
        add("CNTP" + suffix, _roll_mean(up, window))
        add("CNTN" + suffix, _roll_mean(down, window))
        add("CNTD" + suffix, _roll_mean(up - down, window))
        positive = _roll_sum(np.maximum(bar_return, 0.0), window)
        negative = _roll_sum(np.maximum(-bar_return, 0.0), window)
        add("SUMP" + suffix, positive / (positive + negative + eps))
        add("SUMN" + suffix, negative / (positive + negative + eps))
        add("SUMD" + suffix, (positive - negative) / (positive + negative + eps))
        add("VMA" + suffix, _roll_mean(v, window) / (v + eps))
        add("VSTD" + suffix, _roll_std(v, window) / (v + eps))
        weighted = np.abs(bar_return) * v
        add("WVMA" + suffix, _roll_std(weighted, window) / (_roll_mean(weighted, window) + eps))
        volume_up = _roll_sum(np.maximum(volume_delta, 0.0), window)
        volume_down = _roll_sum(np.maximum(-volume_delta, 0.0), window)
        add("VSUMP" + suffix, volume_up / (volume_up + volume_down + eps))
        add("VSUMN" + suffix, volume_down / (volume_up + volume_down + eps))
        add("VSUMD" + suffix, (volume_up - volume_down) / (volume_up + volume_down + eps))

    matrix = np.column_stack(columns)
    return names, matrix


def causality_check(bars, indices, tolerance=1e-9):
    """Recompute on a truncated history; the row for the last bar must not move."""
    import numpy as np
    names, full = factor_matrix(bars)
    moved = {}
    checked = 0
    for index in indices:
        _prefix_names, prefix = factor_matrix(bars[:index + 1])
        if prefix.shape[1] != full.shape[1]:
            continue
        checked += 1
        before = prefix[-1]
        after = full[index]
        bad = ~np.isclose(before, after, rtol=tolerance, atol=1e-12)
        bad |= np.isnan(before) & ~np.isnan(after)
        for position in np.flatnonzero(bad):
            moved.setdefault(names[position], 0)
            moved[names[position]] += 1
    return {"factors": len(names), "checked": checked,
            "factors_that_moved": moved,
            "passed": not moved}


def _baseline_features(bars):
    """What the strategy engine already reads, as a numeric matrix."""
    import numpy as np
    from .lookahead import indicator_series
    series = indicator_series(bars)
    close = np.array([bar["close"] for bar in bars], dtype=float)
    high = np.array([bar["high"] for bar in bars], dtype=float)
    low = np.array([bar["low"] for bar in bars], dtype=float)
    volume = np.array([bar.get("volume", 0.0) or 0.0 for bar in bars], dtype=float)
    atr = series["atr"]
    span = np.where(series["bb_upper"] - series["bb_lower"] > 0,
                    series["bb_upper"] - series["bb_lower"], np.nan)
    don_span = np.where(series["donchian_upper"] - series["donchian_lower"] > 0,
                        series["donchian_upper"] - series["donchian_lower"], np.nan)
    features = np.column_stack([
        atr / close,
        series["rsi_14"] / 100.0,
        series["ema_20"] / close - 1.0,
        series["ema_50"] / close - 1.0,
        (series["ema_20"] - series["ema_50"]) / atr,
        (close - series["bb_mid"]) / span,
        (close - series["donchian_lower"]) / don_span,
        series["macd_hist"] / atr,
        close / np.concatenate(([close[0]], close[:-1])) - 1.0,
        series["efficiency"],
        (high - low) / close,
        (close - low) / np.where(high - low > 0, high - low, np.nan),
        np.log(volume + 1.0),
    ])
    names = ["atr_pct", "rsi", "ema20_dist", "ema50_dist", "ema_gap_atr", "bb_pos",
             "donchian_pos", "macd_hist_atr", "last_return", "efficiency",
             "bar_range", "close_position", "log_volume"]
    return names, features


def _targets(bars):
    """Next bar's executable return: enter at its open, leave at its close."""
    import numpy as np
    close = np.array([bar["close"] for bar in bars], dtype=float)
    opens = np.array([bar["open"] for bar in bars], dtype=float)
    out = np.full(len(bars), np.nan)
    out[:-1] = close[1:] / opens[1:] - 1.0
    return out


def _ranks(values):
    import numpy as np
    order = np.argsort(values, kind="mergesort")
    ranks = np.empty(len(values), dtype=float)
    ranks[order] = np.arange(len(values), dtype=float)
    return ranks


def _spearman(left, right):
    import numpy as np
    mask = np.isfinite(left) & np.isfinite(right)
    if mask.sum() < 30:
        return None
    a = _ranks(left[mask])
    b = _ranks(right[mask])
    a = a - a.mean()
    b = b - b.mean()
    denominator = math.sqrt(float((a * a).sum() * (b * b).sum()))
    return float((a * b).sum() / denominator) if denominator else None


def _ridge(train_x, train_y, test_x, penalty=1.0):
    import numpy as np
    mean = train_x.mean(axis=0)
    std = train_x.std(axis=0)
    std[std == 0] = 1.0
    x = (train_x - mean) / std
    x_test = (test_x - mean) / std
    gram = x.T @ x + penalty * np.eye(x.shape[1])
    weights = np.linalg.solve(gram, x.T @ train_y)
    return x_test @ weights


def information_test(bars, folds=5, warmup=60, train_share=0.5, penalty=1.0):
    """Out-of-sample rank correlation of the existing features, with and without the factors."""
    import numpy as np
    names, factors = factor_matrix(bars)
    _baseline_names, baseline = _baseline_features(bars)
    target = _targets(bars)
    rows = np.arange(warmup, len(bars))
    valid = np.isfinite(target[rows])
    rows = rows[valid]
    if len(rows) < 400:
        raise ValueError("insufficient_rows_for_information_test")
    start = int(len(rows) * train_share)
    test_blocks = np.array_split(rows[start:], folds)

    baseline_ic = []
    combined_ic = []
    factor_ic = {name: [] for name in names}
    for block in test_blocks:
        train = rows[:start]
        train_y = target[train]
        keep = np.isfinite(train_y)
        train = train[keep]
        train_y = train_y[keep]
        if len(train) < 100:
            continue
        test_y = target[block]
        usable = np.isfinite(test_y)
        block_used = block[usable]
        test_y = test_y[usable]
        base_train = baseline[train]
        base_test = baseline[block_used]
        good_train = np.isfinite(base_train).all(axis=1)
        good_test = np.isfinite(base_test).all(axis=1)
        if good_train.sum() < 100 or good_test.sum() < 30:
            continue
        prediction = _ridge(base_train[good_train], train_y[good_train],
                            base_test[good_test], penalty)
        ic = _spearman(prediction, test_y[good_test])
        if ic is not None:
            baseline_ic.append(ic)
        factor_train = factors[train]
        factor_test = factors[block_used]
        both_train = good_train & np.isfinite(factor_train).all(axis=1)
        both_test = good_test & np.isfinite(factor_test).all(axis=1)
        if both_train.sum() >= 100 and both_test.sum() >= 30:
            stacked_train = np.hstack([base_train[both_train], factor_train[both_train]])
            stacked_test = np.hstack([base_test[both_test], factor_test[both_test]])
            prediction = _ridge(stacked_train, train_y[both_train], stacked_test, penalty)
            ic = _spearman(prediction, test_y[both_test])
            if ic is not None:
                combined_ic.append(ic)
            for position, name in enumerate(names):
                value = _spearman(factor_test[both_test][:, position], test_y[both_test])
                if value is not None:
                    factor_ic[name].append(value)

    def summary(values):
        if not values:
            return None
        array = np.asarray(values, dtype=float)
        mean = float(array.mean())
        sd = float(array.std(ddof=1)) if array.size > 1 else 0.0
        t_stat = mean / (sd / math.sqrt(array.size)) if sd else 0.0
        return {"folds": int(array.size), "mean_ic": round(mean, 6),
                "ic_sd": round(sd, 6), "t_stat": round(t_stat, 3),
                "folds_positive": int((array > 0).sum())}

    scored = {name: summary(values) for name, values in factor_ic.items() if values}
    ranked = sorted(scored.items(), key=lambda item: -abs(item[1]["mean_ic"]))
    threshold = 3.0 / math.sqrt(len(rows))
    return {
        "factors": len(names),
        "baseline_features": len(_baseline_names),
        "test_rows": int(len(rows) - start),
        "baseline": summary(baseline_ic),
        "with_factors": summary(combined_ic),
        "best_single_factors": [{"factor": name, **stats} for name, stats in ranked[:10]],
        "bonferroni_ic_threshold": round(threshold, 6),
        "factors_clearing_threshold": sum(
            1 for _name, stats in ranked if abs(stats["mean_ic"]) >= threshold),
    }


def decile_spread(bars, factor_names, folds=5, warmup=60, train_share=0.5):
    """Economic size of each factor: top-decile minus bottom-decile next-bar return.

    A rank correlation of 0.05 sounds like information until it is priced. This
    reports the same factors as basis points per bar, out of sample in time, so
    the number can be held next to the round-trip cost the strategy has to pay.
    """
    import numpy as np
    names, factors = factor_matrix(bars)
    target = _targets(bars)
    rows = np.arange(warmup, len(bars))
    rows = rows[np.isfinite(target[rows])]
    start = int(len(rows) * train_share)
    blocks = np.array_split(rows[start:], folds)
    wanted = [names.index(name) for name in factor_names if name in names]
    out = {}
    for position in wanted:
        per_fold = []
        for block in blocks:
            values = factors[block, position]
            returns = target[block]
            usable = np.isfinite(values) & np.isfinite(returns)
            values, returns = values[usable], returns[usable]
            if len(values) < 100:
                continue
            order = np.argsort(values)
            count = max(1, len(values) // 10)
            bottom = returns[order[:count]].mean()
            top = returns[order[-count:]].mean()
            per_fold.append(float((top - bottom) * 10000.0))
        if not per_fold:
            continue
        array = np.asarray(per_fold)
        sd = float(array.std(ddof=1)) if array.size > 1 else 0.0
        out[names[position]] = {
            "spread_bps": round(float(array.mean()), 3),
            "folds": int(array.size),
            "t_stat": round(float(array.mean() / (sd / math.sqrt(array.size))), 3) if sd else None,
            "folds_positive": int((array > 0).sum()),
        }
    return out
