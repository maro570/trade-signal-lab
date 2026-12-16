"""Canonical Exness analysis timeframes.

D1/W1/MN are intentionally excluded, and 30m and 4h were dropped on the owner's
request, so TIMEFRAMES derives to 1m, 5m, 15m and 1h.
"""
from __future__ import annotations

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
