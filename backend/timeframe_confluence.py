"""Fail-closed multi-timeframe confluence rules for the supported intraday frames."""
from __future__ import annotations

from typing import Any

TIMEFRAME_RANKS = {
    "1m": 1,
    "5m": 2,
    "15m": 3,
    "30m": 4,
    "1h": 5,
    "4h": 6,
}

_BULLISH = {"BUY", "CALL"}
_BEARISH = {"SELL", "PUT"}
_VALID_DIRECTIONS = _BULLISH | _BEARISH | {"WAIT"}


def resolve_multi_timeframe(primary_timeframe: str, results: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Resolve a research-only signal; higher frames may veto, lower frames never reverse."""
    if primary_timeframe not in TIMEFRAME_RANKS:
        raise ValueError("unsupported_primary_timeframe")
    if primary_timeframe not in results:
        raise ValueError("primary_timeframe_result_missing")

    primary = results[primary_timeframe]
    primary_direction = str(primary.get("direction", "WAIT")).upper()
    if primary_direction not in _VALID_DIRECTIONS:
        primary_direction = "WAIT"

    higher: list[dict[str, str]] = []
    lower: list[dict[str, str]] = []
    for timeframe, report in results.items():
        if timeframe not in TIMEFRAME_RANKS:
            raise ValueError(f"unsupported_timeframe:{timeframe}")
        if timeframe == primary_timeframe:
            continue
        direction = str(report.get("direction", "WAIT")).upper()
        if direction not in _VALID_DIRECTIONS:
            direction = "WAIT"
        item = {"timeframe": timeframe, "direction": direction}
        (higher if TIMEFRAME_RANKS[timeframe] > TIMEFRAME_RANKS[primary_timeframe] else lower).append(item)

    higher_directional = [item for item in higher if item["direction"] != "WAIT"]
    higher_sides = {
        "bullish" if item["direction"] in _BULLISH else "bearish"
        for item in higher_directional
    }
    higher_conflict = len(higher_sides) > 1
    primary_side = (
        "bullish" if primary_direction in _BULLISH
        else "bearish" if primary_direction in _BEARISH
        else None
    )
    primary_conflict = bool(
        primary_side and any(
            ("bullish" if item["direction"] in _BULLISH else "bearish") != primary_side
            for item in higher_directional
        )
    )
    blocked = primary_direction == "WAIT" or higher_conflict or primary_conflict
    direction = "WAIT" if blocked else primary_direction
    reasons = []
    if higher_conflict:
        reasons.append("تضارب بين الأطر الزمنية الأعلى؛ لا توجد إشارة")
    elif primary_conflict:
        reasons.append("الإطار الأعلى يعارض الإطار الأساسي؛ لا توجد إشارة")
    elif primary_direction == "WAIT":
        reasons.append("الإطار الأساسي لم ينتج إشارة")
    else:
        reasons.append("الإطار الأعلى لا يعارض الإشارة؛ النتيجة بحثية وليست أمر تداول")

    return {
        "direction": direction,
        "quality": "rejected" if blocked else primary.get("quality", "unknown"),
        "decision": "NO_TRADE" if blocked else "RESEARCH_SIGNAL",
        "conflict": higher_conflict or primary_conflict,
        "higher_timeframe_evidence": higher,
        "ignored_lower_timeframes": lower,
        "reasons": reasons,
        "execution": "analysis_only",
    }
