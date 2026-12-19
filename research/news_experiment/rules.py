"""Rules, signals and trade simulation for the news experiment.

The rules are the project's own six strategy families, called exactly as the live engine
calls them (`backend/strategy_engine.py`), on a trailing window of completed bars only. The
trade mechanics mirror the live ATR levels (`backend/auto_live.py::compute_levels`): a stop
at 1.5 ATR(14) and a target at 1.5 ATR x 4/3, i.e. 1.333R.

Two deliberate differences from live, both fixed in the pre-registration:

* entry is the open of the bar after the signal bar, never the signal bar's close, so the
  backtest cannot buy a price the live system only saw afterwards;
* a position is closed at the first of stop, target, or a fixed maximum holding period,
  because this experiment needs a bounded R per trade and live has no time stop.

Nothing here places orders or reads a live journal.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, asdict

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from strategy_engine import evaluate_strategies  # noqa: E402

STOP_ATR_MULTIPLE = 1.5
TARGET_RATIO = 4.0 / 3.0          # live default: target = 4/3 of the stop distance
MAX_HOLD_BARS = 72                # 3 days on 1h; declared, not tuned
MIN_WINDOW = 60                   # strategy_engine refuses fewer
DEFAULT_WINDOW = 200


@dataclass(frozen=True)
class Signal:
    symbol: str
    index: int
    time_utc: str
    direction: str
    atr: float
    score: float
    regime: str
    votes: dict


@dataclass(frozen=True)
class Trade:
    symbol: str
    signal_time: str
    entry_time: str
    exit_time: str
    direction: str
    entry: float
    stop: float
    target: float
    exit: float
    r: float
    exit_reason: str
    bars_held: int
    regime: str
    score: float


def _bar_rows(bars: list[dict]) -> list[dict]:
    return [{"open": b["open"], "high": b["high"], "low": b["low"], "close": b["close"]}
            for b in bars]


def generate_signals(bars: list[dict], symbol: str, timeframe: str = "1h",
                     window: int = DEFAULT_WINDOW, config: dict | None = None,
                     first_index: int | None = None,
                     last_index: int | None = None) -> list[Signal]:
    """One decision per completed bar, using only bars up to and including that bar."""
    if window < MIN_WINDOW:
        raise ValueError("window_below_engine_minimum")
    rows = _bar_rows(bars)
    start = max(window, first_index if first_index is not None else window)
    stop = len(rows) - 1 if last_index is None else min(last_index, len(rows) - 1)
    out: list[Signal] = []
    for index in range(start, stop + 1):
        report = evaluate_strategies(rows[index - window + 1:index + 1], timeframe,
                                     config=config, market="forex")
        if report["direction"] not in {"BUY", "SELL"}:
            continue
        out.append(Signal(
            symbol=symbol,
            index=index,
            time_utc=bars[index]["start"],
            direction=report["direction"],
            atr=float(report["atr"]),
            score=float(report["score"]),
            regime=report["market_regime"],
            votes=report["votes"],
        ))
    return out


def simulate(signal: Signal, bars: list[dict], spread_price: float,
             max_hold_bars: int = MAX_HOLD_BARS) -> Trade | None:
    """Walk the bars after the signal bar and resolve the trade at stop, target or timeout."""
    entry_index = signal.index + 1
    if entry_index >= len(bars) or signal.atr <= 0:
        return None
    risk = STOP_ATR_MULTIPLE * signal.atr
    if risk <= 0:
        return None
    raw_entry = bars[entry_index]["open"]
    if risk / raw_entry > 0.02:          # the live engine refuses this volatility
        return None
    half_spread = spread_price / 2.0
    sign = 1.0 if signal.direction == "BUY" else -1.0
    entry = raw_entry + sign * half_spread
    # The stop and target are price levels in the market, so they are set from the raw
    # open and not shifted by the spread. Shifting them would let the trade earn half the
    # spread back on the way out and understate the cost of the round trip.
    stop = raw_entry - sign * risk
    target = raw_entry + sign * risk * TARGET_RATIO
    if stop <= 0 or target <= 0:
        return None

    exit_price, reason, bars_held = None, "time", 0
    last = min(entry_index + max_hold_bars, len(bars) - 1)
    for index in range(entry_index, last + 1):
        bar = bars[index]
        bars_held = index - entry_index + 1
        hit_stop = bar["low"] <= stop if sign > 0 else bar["high"] >= stop
        hit_target = bar["high"] >= target if sign > 0 else bar["low"] <= target
        if hit_stop:
            # A bar that opens beyond the stop is a gap: the fill is the open, not the stop.
            gapped = (bar["open"] <= stop) if sign > 0 else (bar["open"] >= stop)
            exit_price, reason = (bar["open"] if gapped else stop), "gap_stop" if gapped else "stop"
            break
        if hit_target:
            exit_price, reason = target, "target"
            break
    if exit_price is None:
        exit_price, reason = bars[last]["close"], "time"
    exit_price = exit_price - sign * half_spread
    r = (exit_price - entry) * sign / risk
    return Trade(
        symbol=signal.symbol,
        signal_time=signal.time_utc,
        entry_time=bars[entry_index]["start"],
        exit_time=bars[entry_index + bars_held - 1]["start"],
        direction=signal.direction,
        entry=round(entry, 6),
        stop=round(stop, 6),
        target=round(target, 6),
        exit=round(exit_price, 6),
        r=round(r, 6),
        exit_reason=reason,
        bars_held=bars_held,
        regime=signal.regime,
        score=signal.score,
    )


def build_trades(bars: list[dict], signals: list[Signal], spread_price: float,
                 max_hold_bars: int = MAX_HOLD_BARS) -> list[Trade]:
    """One position at a time per symbol: a signal that arrives while a trade is open is skipped."""
    trades: list[Trade] = []
    busy_until = -1
    for signal in signals:
        if signal.index <= busy_until:
            continue
        trade = simulate(signal, bars, spread_price, max_hold_bars)
        if trade is None:
            continue
        trades.append(trade)
        busy_until = signal.index + trade.bars_held
    return trades


def to_dict(trade: Trade) -> dict:
    return asdict(trade)
