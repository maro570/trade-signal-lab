"""When the market is not worth trading, and why.

The scan was taking candidates in hours when the market is effectively flat: the daily
rollover, the Friday close, the weekend, and stretches where the recent range is a
fraction of its own average. Those trades lose without having a reason to exist, and
they pollute the ledger with outcomes that say nothing about the signal.

This module answers one question for one market at one moment: is this worth a
candidate? It does not size, decide direction, or touch a threshold that matters. A
refusal is a skip with a reason attached, and the scan moves on.

The hours are UTC because the broker's day is UTC, and they are stated as windows
rather than as a single magic hour so the reason travels with the decision.
"""
from __future__ import annotations

import statistics
from datetime import datetime, timezone
from typing import Any, Iterable

# The daily rollover: spreads widen and liquidity thins as the trading day is settled.
ROLLOVER_START_HOUR_UTC = 21
ROLLOVER_END_HOUR_UTC = 22
# Friday's last hour before the weekend gap, and the Sunday reopen.
FRIDAY_CLOSE_HOUR_UTC = 20
SUNDAY_OPEN_HOUR_UTC = 21

# A market whose recent range is less than this share of its own longer average is flat
# rather than quiet: there is nothing for a breakout or a momentum family to work with.
LIQUIDITY_MINIMUM_RATIO = 0.5
SHORT_WINDOW = 14
LONG_WINDOW = 96


def session_state(now_utc: datetime) -> dict[str, Any]:
    """The trading session at this moment, or the reason the market is shut."""
    moment = now_utc.astimezone(timezone.utc)
    weekday = moment.weekday()          # Monday 0 .. Sunday 6
    hour = moment.hour
    if weekday == 5:                     # Saturday
        return {"open": False, "session": "closed", "reason": "market_closed_weekend"}
    if weekday == 6 and hour < SUNDAY_OPEN_HOUR_UTC:   # Sunday before the reopen
        return {"open": False, "session": "closed", "reason": "market_closed_weekend"}
    if weekday == 4 and hour >= FRIDAY_CLOSE_HOUR_UTC:  # Friday, last hour
        return {"open": False, "session": "closed", "reason": "market_closed_weekend_gap_risk"}
    if ROLLOVER_START_HOUR_UTC <= hour < ROLLOVER_END_HOUR_UTC:
        return {"open": False, "session": "rollover", "reason": "market_rollover_widest_spread"}
    if 7 <= hour < 12:
        return {"open": True, "session": "london", "reason": ""}
    if 12 <= hour < 16:
        return {"open": True, "session": "london_new_york_overlap", "reason": ""}
    if 16 <= hour < 20:
        return {"open": True, "session": "new_york", "reason": ""}
    return {"open": True, "session": "asia_pacific", "reason": ""}


def _ranges(candles: Iterable[Any]) -> list[float]:
    out: list[float] = []
    for candle in candles:
        get = (lambda key: candle.get(key)) if isinstance(candle, dict) else (lambda key: getattr(candle, key))
        try:
            high, low = float(get("high")), float(get("low"))
        except (TypeError, ValueError):
            continue
        if high > 0 and low > 0 and high >= low:
            out.append(high - low)
    return out


def liquidity_state(candles: Iterable[Any], *, short_window: int = SHORT_WINDOW,
                    long_window: int = LONG_WINDOW,
                    minimum_ratio: float = LIQUIDITY_MINIMUM_RATIO) -> dict[str, Any]:
    """How the recent range compares with its own longer average.

    The ratio is measured on the candles the scan already holds, so it costs nothing and
    cannot disagree with what the engines saw. Too few candles is not evidence of a dead
    market, so it returns unknown rather than refusing.
    """
    ranges = _ranges(candles)
    if len(ranges) < max(short_window, 4):
        return {"ratio": None, "liquid": None, "reason": "not_enough_candles_to_measure_liquidity"}
    short = statistics.median(ranges[-short_window:])
    long_sample = ranges[-max(long_window, short_window):]
    baseline = statistics.median(long_sample)
    if baseline <= 0:
        return {"ratio": None, "liquid": None, "reason": "flat_baseline_range"}
    ratio = round(short / baseline, 4)
    return {
        "ratio": ratio,
        "liquid": ratio >= minimum_ratio,
        "reason": "" if ratio >= minimum_ratio else "market_range_below_half_its_average",
    }


def allow(now_utc: datetime, candles: Iterable[Any]) -> dict[str, Any]:
    """Whether this market is worth a candidate right now, with the reason if not."""
    session = session_state(now_utc)
    if not session["open"]:
        return {"allowed": False, "session": session["session"],
                "reason": session["reason"], "liquidity_ratio": None}
    liquidity = liquidity_state(candles)
    if liquidity["liquid"] is False:
        return {"allowed": False, "session": session["session"],
                "reason": liquidity["reason"], "liquidity_ratio": liquidity["ratio"]}
    return {"allowed": True, "session": session["session"], "reason": "",
            "liquidity_ratio": liquidity["ratio"]}
