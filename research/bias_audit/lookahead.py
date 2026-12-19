"""Is a decision at bar t computed from bars up to t, and only those?

Four checks, each answering a different question. They are written against the
production evaluator, `backend/strategy_engine.evaluate_strategies`, not against
a copy of it, so what passes here is the code that runs.

1. `window_length_invariance` - the same bar, decided from windows of different
   lengths. The live path hands the engine the newest 512 closed candles; the
   walk-forward harness hands it every bar from the start of the series. If those
   two disagree on the same bar, a backtest number and a live decision are not
   the same number, whatever either is worth.
2. `repaint_check` - the report the engine produces for bar t, computed at t,
   against the same report recomputed later once 200 more bars exist. A number
   that moves is a number the strategy never had.
3. `prefix_invariance` - a signal series recomputed on a truncated history must
   agree with the full-history series on every bar they share. This is the check
   that catches centred windows, `bfill`, and whole-sample normalisation, and it
   is the one form of lookahead that a last-bar-only API cannot even express.
   `leaking_model` is the positive control: a deliberately leaking signal
   function that this test must fail, so a pass means something.
4. `forming_bar_check` - what a decision would do if a half-formed bar ever
   reached the engine, measured on 1m bars aggregated to a coarser frame.

`trade_series` reproduces the loop in `backend/historical_validation.py`
(decision from `rows[:i]`, entry at bar i open, exit at bar i close, cost per
round trip) and returns the trades themselves, which the harness does not expose.
`leak_value` then prices the one thing a leak would have bought: the same
decisions made with one extra bar of hindsight.

Research only: reads bars, calls the pure evaluator, sends nothing.
"""
from __future__ import annotations

import os
import sys

_ENGINE = None


def _evaluate(rows, timeframe, market="crypto", config=None):
    """Call the production evaluator, loading it on first use."""
    global _ENGINE
    if _ENGINE is None:
        backend = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__)))), "backend")
        if backend not in sys.path:
            sys.path.insert(0, backend)
        from strategy_engine import evaluate_strategies  # noqa: WPS433
        _ENGINE = evaluate_strategies
    return _ENGINE(rows, timeframe, config=config, market=market)


def _direction(report):
    return report.get("direction", "WAIT")


def window_length_invariance(rows, indices, timeframe, market="crypto",
                             windows=(512, 1000, 2000), config=None):
    """Decide the same bar from different history lengths and count disagreements."""
    checked = 0
    mismatches = []
    for index in indices:
        end = index + 1
        directions = {}
        for window in windows:
            start = max(0, end - window)
            if end - start < 60:
                continue
            directions[window] = _direction(_evaluate(rows[start:end], timeframe, market, config))
        if len(directions) < 2:
            continue
        checked += 1
        if len(set(directions.values())) > 1:
            mismatches.append({"index": index, "timestamp": rows[index]["timestamp"],
                               "directions": directions})
    return {"checked": checked, "mismatch_count": len(mismatches),
            "mismatches": mismatches[:20], "windows": list(windows)}


def indicator_series(rows):
    """Causal per-bar indicator values, the way a vectorised implementation would hold them.

    Returned as a dict of equal-length lists so a value for bar t can be read
    out of a run over `rows[:t+1]` and out of a run over the whole series and
    compared. Every value here is a recursion or a window ending at t; nothing
    reads a later bar.
    """
    import numpy as np
    close = np.array([bar["close"] for bar in rows], dtype=float)
    high = np.array([bar["high"] for bar in rows], dtype=float)
    low = np.array([bar["low"] for bar in rows], dtype=float)

    def ema(values, period):
        alpha = 2.0 / (period + 1.0)
        out = np.empty_like(values)
        out[0] = values[0]
        for i in range(1, len(values)):
            out[i] = alpha * values[i] + (1.0 - alpha) * out[i - 1]
        return out

    ema20, ema50 = ema(close, 20), ema(close, 50)
    macd = ema(close, 12) - ema(close, 26)
    signal = ema(macd, 9)

    # RSI on Wilder's smoothing, then ATR on the same smoothing.
    delta = np.diff(close, prepend=close[0])
    gain = np.where(delta > 0, delta, 0.0)
    loss = np.where(delta < 0, -delta, 0.0)
    rsi = np.full(len(close), 50.0)
    avg_gain, avg_loss = 0.0, 0.0
    for i in range(1, len(close)):
        avg_gain = (avg_gain * 13.0 + gain[i]) / 14.0
        avg_loss = (avg_loss * 13.0 + loss[i]) / 14.0
        rsi[i] = 100.0 - 100.0 / (1.0 + avg_gain / avg_loss) if avg_loss else 100.0

    tr = np.empty(len(close))
    for i in range(len(close)):
        previous = close[i - 1] if i else close[i]
        tr[i] = max(high[i] - low[i], abs(high[i] - previous), abs(low[i] - previous))
    atr = np.empty(len(close))
    atr[0] = tr[0]
    for i in range(1, len(close)):
        atr[i] = (atr[i - 1] * 13.0 + tr[i]) / 14.0

    bb_mid = np.empty(len(close))
    bb_up = np.empty(len(close))
    bb_low = np.empty(len(close))
    don_up = np.empty(len(close))
    don_low = np.empty(len(close))
    efficiency = np.empty(len(close))
    for i in range(len(close)):
        window = close[max(0, i - 19):i + 1]
        mid = float(window.mean())
        std = float(window.std())
        bb_mid[i] = mid
        bb_up[i] = mid + 2.0 * std
        bb_low[i] = mid - 2.0 * std
        highs = high[max(0, i - 20):i]
        lows = low[max(0, i - 20):i]
        don_up[i] = float(highs.max()) if len(highs) else high[i]
        don_low[i] = float(lows.min()) if len(lows) else low[i]
        tail = close[max(0, i - 14):i + 1]
        path = float(np.abs(np.diff(tail)).sum()) if len(tail) > 1 else 0.0
        efficiency[i] = abs(tail[-1] - tail[0]) / path if path else 0.0

    return {"ema_20": ema20, "ema_50": ema50, "rsi_14": rsi, "atr": atr,
            "bb_mid": bb_mid, "bb_upper": bb_up, "bb_lower": bb_low,
            "donchian_upper": don_up, "donchian_lower": don_low,
            "macd_hist": macd - signal, "efficiency": efficiency}


def repaint_check(rows, indices, horizon=200):
    """Does bar t's indicator value change once `horizon` later bars exist?

    The full series is computed once; for each sampled t the same series is
    recomputed on `rows[:t+1]` and the value for t is compared. A difference
    means the number was rewritten after the fact - the classic repaint.
    """
    import numpy as np
    full = indicator_series(rows)
    repainted = {}
    checked = 0
    for index in indices:
        if index + 1 + horizon > len(rows):
            continue
        prefix = indicator_series(rows[:index + 1])
        checked += 1
        for name, series in full.items():
            before = float(prefix[name][index])
            after = float(series[index])
            if not np.isclose(before, after, rtol=1e-9, atol=1e-12):
                repainted.setdefault(name, []).append(
                    {"index": index, "at_t": before, "later": after})
    return {"checked": checked, "horizon": horizon,
            "repainted_indicators": {name: len(hits) for name, hits in repainted.items()},
            "examples": {name: hits[:3] for name, hits in repainted.items()}}


def repaint_control(rows):
    """Positive control: a pivot that is only confirmed two bars later, so it repaints."""
    close = [bar["close"] for bar in rows]
    out = []
    for index in range(len(close)):
        future = close[index + 2] if index + 2 < len(close) else close[index]
        out.append("BUY" if future > close[index] else "SELL")
    return out


def report_field_drift(rows, indices, timeframe, market="crypto", windows=(512, 2000), config=None):
    """How far the reported indicator values move when the history length changes."""
    worst = {}
    checked = 0
    for index in indices:
        end = index + 1
        reports = {}
        for window in windows:
            start = max(0, end - window)
            if end - start < 60:
                continue
            reports[window] = _evaluate(rows[start:end], timeframe, market, config)
        if len(reports) < 2:
            continue
        checked += 1
        first, last = reports[windows[0]], reports[windows[-1]]
        for key in ("atr", "atr_pct", "rsi_14", "ema_20", "ema_50"):
            a, b = first.get(key), last.get(key)
            if isinstance(a, float) and isinstance(b, float):
                drift = abs(a - b)
                worst[key] = max(worst.get(key, 0.0), drift)
    return {"checked": checked, "worst_absolute_drift": {k: round(v, 10) for k, v in worst.items()}}


def prefix_invariance(signal_model, rows, indices):
    """A signal series on a truncated history must match the full one, bar for bar."""
    full = signal_model(rows)
    checked = 0
    mismatches = []
    for index in indices:
        truncated = signal_model(rows[:index + 1])
        if truncated is None or index >= len(full):
            continue
        checked += 1
        if truncated[-1] != full[index]:
            mismatches.append({"index": index, "truncated": truncated[-1],
                               "full": full[index]})
    return {"checked": checked, "mismatch_count": len(mismatches),
            "mismatches": mismatches[:20]}


def leaking_model(rows):
    """Positive control: a signal that standardises each bar against the whole sample."""
    closes = [bar["close"] for bar in rows]
    mean = sum(closes) / len(closes)
    variance = sum((value - mean) ** 2 for value in closes) / len(closes)
    std = variance ** 0.5 or 1.0
    return ["BUY" if (value - mean) / std > 0 else "SELL" for value in closes]


def causal_model(rows):
    """Control that should pass: each bar against the 20 bars ending at it."""
    closes = [bar["close"] for bar in rows]
    out = []
    for index, value in enumerate(closes):
        window = closes[max(0, index - 19):index + 1]
        mean = sum(window) / len(window)
        out.append("BUY" if value > mean else "SELL")
    return out


def trade_series(rows, timeframe, market="crypto", cost_bps=0.0,
                 split_ratio=0.6, strategies=None, config=None):
    """Reproduce the walk-forward loop and keep the trades.

    Identical to `backend.historical_validation.walk_forward_evaluate` in timing:
    the decision for bar i is made from `rows[:i]`, the trade enters at bar i's
    open and leaves at bar i's close, and `cost_bps` is charged per trade.
    """
    if not 0.5 <= split_ratio <= 0.85:
        raise ValueError("split_ratio_out_of_range")
    split = int(len(rows) * float(split_ratio))
    if split < 60 or len(rows) - split < 30:
        raise ValueError("insufficient_windows")
    trades = {}
    for i in range(split, len(rows)):
        report = _evaluate(rows[:i], timeframe, market, config)
        current = rows[i]
        gross_bps = (current["close"] / current["open"] - 1.0) * 10000.0
        for signal in report["strategy_signals"]:
            key = signal["strategy"]
            direction = signal["direction"]
            if direction not in {"BUY", "SELL"}:
                continue
            signed = gross_bps if direction == "BUY" else -gross_bps
            trades.setdefault(key, []).append(round(signed - cost_bps, 8))
        consensus = _direction(report)
        if consensus in {"BUY", "SELL"}:
            signed = gross_bps if consensus == "BUY" else -gross_bps
            trades.setdefault("consensus", []).append(round(signed - cost_bps, 8))
    return {"trades": trades, "split": split, "bars": len(rows)}


def leak_value(rows, timeframe, market="crypto", cost_bps=0.0, split_ratio=0.6, config=None):
    """Price one bar of hindsight: same trade, decided with bar i's close included."""
    split = int(len(rows) * float(split_ratio))
    honest = []
    peeking = []
    flips = 0
    acted = 0
    for i in range(split, len(rows)):
        now = _direction(_evaluate(rows[:i], timeframe, market, config))
        peek = _direction(_evaluate(rows[:i + 1], timeframe, market, config))
        current = rows[i]
        gross_bps = (current["close"] / current["open"] - 1.0) * 10000.0
        for direction, bucket in ((now, honest), (peek, peeking)):
            if direction in {"BUY", "SELL"}:
                bucket.append((gross_bps if direction == "BUY" else -gross_bps) - cost_bps)
        if now in {"BUY", "SELL"} or peek in {"BUY", "SELL"}:
            acted += 1
        if now != peek:
            flips += 1
    def mean(values):
        return round(sum(values) / len(values), 4) if values else None
    return {"bars": len(rows) - split, "decisions_compared": acted,
            "direction_flips": flips,
            "honest_trades": len(honest), "honest_mean_bps": mean(honest),
            "peeking_trades": len(peeking), "peeking_mean_bps": mean(peeking),
            "hindsight_gain_bps": (round(mean(peeking) - mean(honest), 4)
                                   if honest and peeking else None)}


def forming_bar_check(bars_1m, frame_seconds, timeframe, market="crypto",
                      buckets=300, fractions=(0.25, 0.5, 0.75), config=None):
    """What a decision does when the newest bar is still forming.

    For each of the last `buckets` completed buckets: build the partial bar as it
    would look at each fraction of the bucket (open from the first 1m bar, high
    and low from the 1m bars seen so far, close from the last of them), decide
    with that partial bar appended, and compare with the decision on the finished
    bar. A decision that differs is a decision the live path would have made on
    information it did not yet have.
    """
    source = bars_1m
    completed, _dropped = _bucket(source, frame_seconds)
    if len(completed) < 120:
        raise ValueError("insufficient_completed_buckets")
    partial_bars = {}
    for bar in source:
        start = bar["timestamp"] - bar["timestamp"] % frame_seconds
        partial_bars.setdefault(start, []).append(bar)
    starts = [bar["timestamp"] for bar in completed][-buckets:]
    results = {}
    for fraction in fractions:
        flips = 0
        compared = 0
        honest_pnl = []
        partial_pnl = []
        for start in starts:
            index = next((i for i, bar in enumerate(completed) if bar["timestamp"] == start), None)
            if index is None or index < 60:
                continue
            group = partial_bars[start]
            take = max(1, int(round(len(group) * fraction)))
            seen = group[:take]
            partial = {
                "timestamp": start,
                "open": seen[0]["open"],
                "high": max(item["high"] for item in seen),
                "low": min(item["low"] for item in seen),
                "close": seen[-1]["close"],
            }
            history = completed[max(0, index - 512):index]
            closed_direction = _direction(_evaluate(history + [completed[index]],
                                                    timeframe, market, config))
            partial_direction = _direction(_evaluate(history + [partial],
                                                     timeframe, market, config))
            compared += 1
            if closed_direction != partial_direction:
                flips += 1
            following = completed[index + 1] if index + 1 < len(completed) else None
            if following is None:
                continue
            gross_bps = (following["close"] / following["open"] - 1.0) * 10000.0
            for direction, bucket in ((closed_direction, honest_pnl),
                                      (partial_direction, partial_pnl)):
                if direction in {"BUY", "SELL"}:
                    bucket.append(gross_bps if direction == "BUY" else -gross_bps)
        def mean(values):
            return round(sum(values) / len(values), 4) if values else None
        results[str(fraction)] = {"compared": compared, "flips": flips,
                                  "flip_rate": round(flips / compared, 6) if compared else None,
                                  "closed_mean_bps": mean(honest_pnl),
                                  "partial_mean_bps": mean(partial_pnl)}
    return {"frame_seconds": frame_seconds, "buckets": len(starts), "by_fraction": results}


def _bucket(bars, frame_seconds):
    buckets = {}
    for bar in bars:
        buckets.setdefault(bar["timestamp"] - bar["timestamp"] % frame_seconds, []).append(bar)
    out = []
    dropped = 0
    expected = frame_seconds // 60
    for start in sorted(buckets):
        group = buckets[start]
        if len(group) != expected:
            dropped += 1
            continue
        out.append({"timestamp": start, "open": group[0]["open"],
                    "high": max(item["high"] for item in group),
                    "low": min(item["low"] for item in group),
                    "close": group[-1]["close"],
                    "volume": sum(item.get("volume", 0.0) for item in group)})
    return out, dropped
