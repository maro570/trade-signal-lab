"""Canonical Exness analysis timeframes.

D1/W1/MN are intentionally excluded, and 30m and 4h were dropped on the owner's
request, so TIMEFRAMES derives to 1m, 5m, 15m and 1h.
"""
from __future__ import annotations

import os

TIMEFRAME_SECONDS = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "1h": 3600,
}
TIMEFRAMES = tuple(TIMEFRAME_SECONDS)
EXNESS_CANDLE_TIMEFRAMES = {
    "1m": "M1",
    "5m": "M5",
    "15m": "M15",
    "1h": "H1",
}


# The frames the sweep actually walks. 1m is out of the default set on the owner's decision
# (2026-12-17): the stop on a 1m candidate sits inside the spread, so the trade is stopped by
# the cost before the market moves, and every 1m candidate in the book failed the cost-per-R
# rule. It stays reachable through the environment so it can come back with a measured case.
# The frame the automated trading path trades. The owner's decision (2026-12-18): the
# automatic path trades the 1-hour frame only, on EURUSD and USDJPY. The other frames stay in
# TIMEFRAMES because charting and research still use them; the sweep, which is the only thing
# that can produce an order, walks this one frame.
TRADING_TIMEFRAME = "1h"
SCAN_TIMEFRAMES_ENV = "LIVE_AUTO_SCAN_TIMEFRAMES"
DEFAULT_SCAN_TIMEFRAMES = (TRADING_TIMEFRAME,)


def scan_timeframes(raw: str | None = None) -> tuple[str, ...]:
    """The configured sweep frames, validated against the supported ones.

    A malformed value raises rather than silently scanning something else: the sweep's size
    and the frames it covers decide what the ledger means.
    """
    value = os.getenv(SCAN_TIMEFRAMES_ENV) if raw is None else raw
    if value is None or not str(value).strip():
        return DEFAULT_SCAN_TIMEFRAMES
    frames: list[str] = []
    for item in str(value).replace(";", ",").split(","):
        key = item.strip().lower()
        if not key:
            continue
        if key not in TIMEFRAME_SECONDS:
            raise ValueError("scan_timeframe_unsupported:" + key)
        if key not in frames:
            frames.append(key)
    if not frames:
        raise ValueError("scan_timeframe_set_empty")
    return tuple(frames)


def trading_timeframe() -> str:
    """The one frame the automated trading path trades.

    Kept as a function so a caller cannot hard-code the frame and drift from the sweep's
    default: the arming gate and the sweep read the same value.
    """
    return TRADING_TIMEFRAME


# Research-only frames.
#
# 4h is deliberately NOT in TIMEFRAMES. The product's frames are the owner's decision and
# 4h was dropped from them, so it stays out of the scan, the universe, the feed and every
# validator that reads TIMEFRAMES. A research frame is aggregated from a frame the broker
# does serve, so it needs no broker support and cannot reach a trading path: only the
# research replay asks for it.
RESEARCH_TIMEFRAME_SECONDS = {**TIMEFRAME_SECONDS, "4h": 4 * 3600}
RESEARCH_TIMEFRAMES = tuple(RESEARCH_TIMEFRAME_SECONDS)

# research frame -> (the served frame it is aggregated from, source bars per bucket)
RESEARCH_RESAMPLE = {"4h": ("1h", 4)}


def bars_per_day(timeframe: str) -> float:
    """How many bars of this frame a 24-hour day holds."""
    return 86400.0 / RESEARCH_TIMEFRAME_SECONDS[timeframe]


def flowstate_scale_factor(timeframe: str) -> float:
    """The flowstate card's scale factor for a frame.

    The card's pretraining seasonality is 24 steps, so the factor is 24 / (bars per day)
    and the sampling rate decides it. Derived rather than tabulated: a frame added to the
    set above cannot inherit a neighbour's factor by copy, and a wrong factor is a wrong
    forecast rather than a crash.
    """
    return 24.0 / bars_per_day(timeframe)
