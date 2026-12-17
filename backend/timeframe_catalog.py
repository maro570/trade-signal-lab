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
SCAN_TIMEFRAMES_ENV = "LIVE_AUTO_SCAN_TIMEFRAMES"
DEFAULT_SCAN_TIMEFRAMES = ("5m", "15m", "1h")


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
