"""Run the three pre-registered hypotheses, once each, exactly as written.

The rules are fixed in research/preregistration_strategies_2026-12-18.md and were written before
anything ran. Nothing here chooses a parameter; it implements the document. Where the document
leaves a reading to be taken, the reading is named in the output rather than buried.

Usage:
    python3 research/run_preregistration.py [--bars /app/data/bench/prereg_1h] [--boot 10000]
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import math
import random
import statistics
from pathlib import Path
from zoneinfo import ZoneInfo

SYMBOLS = ("EURUSD", "XAUUSD", "XAGUSD")
ATR_PERIOD = 14
STOP_ATR = 1.5
TARGET_R = 2.0
MAX_HOLD = 24
DONCHIAN = 20
RSI_PERIOD = 7
RSI_LOW, RSI_HIGH = 20.0, 80.0
EMA_FAST, EMA_SLOW = 20, 50
LONDON = ZoneInfo("Europe/London")


def load_bars(path: Path) -> list[dict]:
    bars = []
    with path.open(newline="") as sink:
        for row in csv.DictReader(sink):
            bars.append({"ts": int(row["timestamp"]), "open": float(row["open"]),
                         "high": float(row["high"]), "low": float(row["low"]),
                         "close": float(row["close"]), "spread": float(row["spread"] or 0.0)})
    bars.sort(key=lambda b: b["ts"])
    return bars


def atr(bars: list[dict], i: int) -> float | None:
    """ATR(14) as the simple mean of the last 14 true ranges, ending at bar i."""
    if i < ATR_PERIOD:
        return None
    trs = []
    for j in range(i - ATR_PERIOD + 1, i + 1):
        prev = bars[j - 1]["close"]
        trs.append(max(bars[j]["high"] - bars[j]["low"],
                       abs(bars[j]["high"] - prev), abs(bars[j]["low"] - prev)))
    return sum(trs) / len(trs)


def rsi(bars: list[dict], i: int, period: int = RSI_PERIOD) -> float | None:
    """Wilder RSI, seeded with the simple mean of the first [period] moves."""
    if i < period + 1:
        return None
    gains, losses = [], []
    for j in range(1, i + 1):
        change = bars[j]["close"] - bars[j - 1]["close"]
        gains.append(max(change, 0.0))
        losses.append(max(-change, 0.0))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for j in range(period, i):
        avg_gain = (avg_gain * (period - 1) + gains[j]) / period
        avg_loss = (avg_loss * (period - 1) + losses[j]) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def rsi_series(bars: list[dict], period: int = RSI_PERIOD) -> list[float | None]:
    """Wilder RSI computed once, incrementally. Recomputing it per bar is O(n^2) and unusable."""
    out: list[float | None] = [None] * len(bars)
    if len(bars) <= period:
        return out
    gains, losses = [], []
    for j in range(1, len(bars)):
        change = bars[j]["close"] - bars[j - 1]["close"]
        gains.append(max(change, 0.0))
        losses.append(max(-change, 0.0))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    out[period] = 100.0 if avg_loss == 0 else 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)
    for j in range(period + 1, len(bars)):
        avg_gain = (avg_gain * (period - 1) + gains[j - 1]) / period
        avg_loss = (avg_loss * (period - 1) + losses[j - 1]) / period
        out[j] = 100.0 if avg_loss == 0 else 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)
    return out


def ema_series(bars: list[dict], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(bars)
    if len(bars) < period:
        return out
    seed = sum(b["close"] for b in bars[:period]) / period
    out[period - 1] = seed
    k = 2.0 / (period + 1.0)
    for i in range(period, len(bars)):
        out[i] = bars[i]["close"] * k + out[i - 1] * (1 - k)
    return out


def simulate(bars: list[dict], signal_index: int, direction: int,
             exit_index: int | None = None) -> dict | None:
    """Entry at the next bar's open; stop 1.5 ATR, target 2R, stop wins ties, 24-bar cap.

    [exit_index] is used only by the fixing reversal, which exits at a named bar's close.
    """
    entry_index = signal_index + 1
    if entry_index >= len(bars):
        return None
    a = atr(bars, signal_index)
    if not a or a <= 0:
        return None
    entry = bars[entry_index]["open"]
    stop_distance = STOP_ATR * a
    stop = entry - direction * stop_distance
    target = entry + direction * TARGET_R * stop_distance
    last = min(len(bars) - 1, entry_index + MAX_HOLD - 1)
    if exit_index is not None:
        last = min(last, exit_index)
    for j in range(entry_index, last + 1):
        if direction > 0:
            if bars[j]["low"] <= stop:
                return {"r": -1.0, "stop_distance": stop_distance, "exit": "stop", "bars": j - entry_index + 1}
            if bars[j]["high"] >= target:
                return {"r": TARGET_R, "stop_distance": stop_distance, "exit": "target", "bars": j - entry_index + 1}
        else:
            if bars[j]["high"] >= stop:
                return {"r": -1.0, "stop_distance": stop_distance, "exit": "stop", "bars": j - entry_index + 1}
            if bars[j]["low"] <= target:
                return {"r": TARGET_R, "stop_distance": stop_distance, "exit": "target", "bars": j - entry_index + 1}
    exit_bar = bars[last]
    return {"r": (exit_bar["close"] - entry) / stop_distance * direction,
            "stop_distance": stop_distance, "exit": "time" if exit_index is None else "fixing_exit",
            "bars": last - entry_index + 1, "entry_spread": bars[entry_index]["spread"]}


def trades_for(bars: list[dict], signal_fn) -> list[dict]:
    """Walk the series once; one position at a time, so a signal while open is ignored."""
    trades, busy_until = [], -1
    for i in range(len(bars)):
        if i <= busy_until:
            continue
        direction = signal_fn(bars, i)
        if not direction:
            continue
        exit_index = signal_fn.exit_index(i) if hasattr(signal_fn, "exit_index") else None
        trade = simulate(bars, i, direction, exit_index)
        if trade is None:
            continue
        spread = trade.pop("entry_spread", bars[i + 1]["spread"])
        cost_r = spread / trade["stop_distance"] if trade["stop_distance"] else 0.0
        trade["net_r"] = trade["r"] - cost_r
        trade["cost_r"] = cost_r
        trade["entry_ts"] = bars[i + 1]["ts"]
        trades.append(trade)
        busy_until = i + trade["bars"]
    return trades


def sig_channel(bars, i):
    if i < DONCHIAN + ATR_PERIOD:
        return 0
    window = bars[i - DONCHIAN:i]
    if bars[i]["close"] > max(b["high"] for b in window):
        return 1
    if bars[i]["close"] < min(b["low"] for b in window):
        return -1
    return 0


def sig_rsi(bars, i):
    value = RSI_SERIES[i] if i < len(RSI_SERIES) else None
    if value is None or i < EMA_SLOW:
        return 0
    fast, slow = EMA_FAST_SERIES[i], EMA_SLOW_SERIES[i]
    if fast is None or slow is None:
        return 0
    if value <= RSI_LOW and fast > slow:
        return 1
    if value >= RSI_HIGH and fast < slow:
        return -1
    return 0


def london_hour(ts: int) -> int:
    return dt.datetime.fromtimestamp(ts, LONDON).hour


def sig_fixing(bars, i):
    # The fix is approximated by the 16:00 London bar, as the pre-registration states. The signal
    # is the sign of the previous 1h bar's return, taken the other way.
    if london_hour(bars[i]["ts"]) != 16 or i < 1:
        return 0
    previous = bars[i]["close"] - bars[i - 1]["close"]
    if previous > 0:
        return -1
    if previous < 0:
        return 1
    return 0


def sig_fixing_exit(i):
    return i + 1


def bootstrap_ci(values: list[float], resamples: int, seed: int = 20261218) -> tuple[float, float]:
    rng = random.Random(seed)
    n = len(values)
    means = []
    for _ in range(resamples):
        means.append(sum(values[rng.randrange(n)] for _ in range(n)) / n)
    means.sort()
    return means[int(0.025 * resamples)], means[int(0.975 * resamples) - 1]


def p_value(values: list[float]) -> float:
    n = len(values)
    if n < 2:
        return 1.0
    mean = statistics.mean(values)
    se = statistics.stdev(values) / math.sqrt(n)
    if se == 0:
        return 1.0
    return math.erfc(abs(mean / se) / math.sqrt(2))


def holm(items: list[tuple[str, float]]) -> dict[str, float]:
    ordered = sorted(items, key=lambda kv: kv[1])
    m, running, out = len(ordered), 0.0, {}
    for index, (name, p) in enumerate(ordered):
        value = min(1.0, (m - index) * p)
        running = max(running, value)
        out[name] = running
    return out


def summarise(name: str, trades: list[dict], resamples: int) -> dict:
    nets = [t["net_r"] for t in trades]
    if not nets:
        return {"hypothesis": name, "trades": 0, "note": "no trades generated"}
    equity, peak, worst = 0.0, 0.0, 0.0
    for value in nets:
        equity += value
        peak = max(peak, equity)
        worst = min(worst, equity - peak)
    lo, hi = bootstrap_ci(nets, resamples) if len(nets) >= 2 else (float("nan"), float("nan"))
    return {"hypothesis": name, "trades": len(nets),
            "mean_net_r": round(statistics.mean(nets), 4),
            "bootstrap_95": [round(lo, 4), round(hi, 4)],
            "win_rate_pct": round(100 * sum(1 for t in trades if t["r"] > 0) / len(trades), 2),
            "total_net_r": round(sum(nets), 2),
            "max_drawdown_r": round(worst, 2),
            "mean_cost_r": round(statistics.mean(t["cost_r"] for t in trades), 4),
            "mean_bars_held": round(statistics.mean(t["bars"] for t in trades), 2),
            "p_raw": round(p_value(nets), 6)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--bars", default="/app/data/bench/prereg_1h")
    parser.add_argument("--boot", type=int, default=10000)
    args = parser.parse_args()
    root = Path(args.bars)

    global EMA_FAST_SERIES, EMA_SLOW_SERIES, RSI_SERIES
    results, samples = [], {}
    for symbol in SYMBOLS:
        path = root / f"{symbol}_1h.csv"
        if not path.exists():
            results.append({"hypothesis": f"missing {symbol}", "note": str(path)})
            continue
        bars = load_bars(path)
        samples[symbol] = {"bars": len(bars),
                           "first": dt.datetime.fromtimestamp(bars[0]["ts"], dt.timezone.utc).isoformat(),
                           "last": dt.datetime.fromtimestamp(bars[-1]["ts"], dt.timezone.utc).isoformat()}
        EMA_FAST_SERIES = ema_series(bars, EMA_FAST)
        EMA_SLOW_SERIES = ema_series(bars, EMA_SLOW)
        RSI_SERIES = rsi_series(bars)
        results.append(summarise(f"A channel breakout {symbol}", trades_for(bars, sig_channel), args.boot))
        results.append(summarise(f"B rsi extreme {symbol}", trades_for(bars, sig_rsi), args.boot))
        if symbol == "EURUSD":
            sig_fixing.exit_index = staticmethod(sig_fixing_exit)
            results.append(summarise("C fixing reversal EURUSD", trades_for(bars, sig_fixing), args.boot))

    tested = [r for r in results if r.get("trades")]
    adjusted = holm([(r["hypothesis"], r["p_raw"]) for r in tested])
    for row in tested:
        row["p_holm"] = round(adjusted[row["hypothesis"]], 6)
        row["kept"] = bool(row["p_holm"] < 0.05 and row["mean_net_r"] > 0)
    report = {
        "preregistration": "research/preregistration_strategies_2026-12-18.md",
        "data": samples,
        "mechanics": {"stop": f"{STOP_ATR} x ATR({ATR_PERIOD})", "target": f"{TARGET_R}R",
                      "stop_wins_ties": True, "max_hold": MAX_HOLD,
                      "entry": "next bar open after the signal bar closes",
                      "cost": "measured spread on the entry bar, charged once",
                      "atr": "simple mean of the last 14 true ranges",
                      "rsi": "Wilder, seeded with a simple mean",
                      "one_position_at_a_time": True},
        "readings_taken": {
            "fixing": ("the 16:00 London bar is located with Europe/London, so it moves with "
                       "daylight saving; the trade enters at that bar's open and exits at its "
                       "close unless the stop or target is touched first"),
            "pooling": "each hypothesis is reported per instrument; Holm is applied across every test shown"},
        "results": results,
        "cost_drag_r_per_trade": round(statistics.mean(
            [r["mean_cost_r"] for r in tested]) if tested else 0.0, 4),
    }
    print(json.dumps(report, indent=1))
    (root.parent / "preregistration_results.json").write_text(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
