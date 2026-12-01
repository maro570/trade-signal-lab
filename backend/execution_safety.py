"""Conservative pre-signal safety checks. Research-only; never sends broker orders.

This module deliberately does not fetch news, broker quotes, or execute trades.
The caller supplies event-calendar observations and market classification.
"""
from __future__ import annotations
import hashlib
import json
import math
from typing import Any
from timeframe_catalog import TIMEFRAME_SECONDS as CANONICAL_TIMEFRAME_SECONDS

TIMEFRAME_SECONDS = CANONICAL_TIMEFRAME_SECONDS


def evaluate_signal_safety(*, symbol: str, timeframe: str, direction: str,
                           market_class: str, candles: list[dict[str, Any]],
                           now_ts: int, last_candle_closed: bool,
                           otc_validation_confirmed: bool = False,
                           events: list[dict[str, Any]] | None = None,
                           news_blackout_before_seconds: int = 900,
                           news_blackout_after_seconds: int = 900,
                           previous_fingerprint: str | None = None,
                           signal_created_at: int | None = None,
                           max_signal_age_seconds: int = 30) -> dict[str, Any]:
    if timeframe not in TIMEFRAME_SECONDS:
        raise ValueError("unsupported timeframe")
    if direction not in {"CALL", "PUT", "BUY", "SELL", "WAIT"}:
        raise ValueError("unsupported direction")
    if market_class not in {"unverified", "real_market", "otc", "composite"}:
        raise ValueError("unsupported market_class")
    if not symbol.strip() or not isinstance(now_ts, int) or now_ts <= 0:
        raise ValueError("symbol and positive integer now_ts are required")
    if news_blackout_before_seconds < 0 or news_blackout_after_seconds < 0 or max_signal_age_seconds < 1:
        raise ValueError("safety windows must be non-negative and max signal age positive")

    reasons: list[str] = []
    warnings: list[str] = []
    valid_rows: list[dict[str, float | int]] = []
    if len(candles) < 60:
        reasons.append("insufficient_candles")
    for index, candle in enumerate(candles):
        try:
            ts = int(candle["timestamp"])
            o, h, low, close = (float(candle[k]) for k in ("open", "high", "low", "close"))
            if ts <= 0 or not all(math.isfinite(v) and v > 0 for v in (o, h, low, close)):
                raise ValueError
            if h < max(o, close, low) or low > min(o, close, h):
                raise ValueError
            valid_rows.append({"timestamp": ts, "open": o, "high": h, "low": low, "close": close})
        except (KeyError, TypeError, ValueError, OverflowError):
            reasons.append(f"invalid_candle_at_index_{index}")
            break
    timestamps = [int(x["timestamp"]) for x in valid_rows]
    interval = TIMEFRAME_SECONDS[timeframe]
    if len(timestamps) >= 2:
        if any(b <= a for a, b in zip(timestamps, timestamps[1:])):
            reasons.append("timestamps_not_strictly_increasing")
        if any(b - a > interval * 2 for a, b in zip(timestamps[-11:], timestamps[-10:])):
            reasons.append("recent_candle_gap")
    if timestamps:
        age = now_ts - timestamps[-1]
        if age < 0:
            reasons.append("last_candle_timestamp_in_future")
        elif age > interval * 2:
            reasons.append("stale_candle_data")
    else:
        age = None
    if not last_candle_closed:
        reasons.append("last_candle_not_confirmed_closed")

    if market_class == "unverified":
        reasons.append("market_class_unverified")
    elif market_class == "otc" and not otc_validation_confirmed:
        reasons.append("otc_requires_separate_validation")
    elif market_class == "composite":
        reasons.append("composite_market_requires_separate_validation")

    matched_events = []
    for event in events or []:
        try:
            event_ts = int(event["timestamp"])
            impact = str(event.get("impact", "high")).lower()
            name = str(event.get("name", "scheduled_event"))[:100]
            if impact not in {"high", "medium", "low"}:
                warnings.append("ignored_event_with_unknown_impact")
                continue
            if impact == "high" and event_ts - news_blackout_before_seconds <= now_ts <= event_ts + news_blackout_after_seconds:
                matched_events.append({"name": name, "timestamp": event_ts, "impact": impact})
        except (KeyError, TypeError, ValueError):
            warnings.append("ignored_malformed_calendar_event")
    if matched_events:
        reasons.append("high_impact_event_blackout")

    fingerprint_payload = {
        "symbol": symbol.strip().upper(), "timeframe": timeframe,
        "direction": direction, "market_class": market_class,
        "last_timestamp": timestamps[-1] if timestamps else None,
    }
    fingerprint = hashlib.sha256(json.dumps(fingerprint_payload, sort_keys=True).encode()).hexdigest()
    if previous_fingerprint and previous_fingerprint == fingerprint:
        reasons.append("duplicate_signal_fingerprint")
    signal_age = None
    if signal_created_at is not None:
        signal_age = now_ts - int(signal_created_at)
        if signal_age < 0 or signal_age > max_signal_age_seconds:
            reasons.append("signal_expired")

    blocked = bool(reasons) or direction == "WAIT"
    return {
        "decision": "NO_TRADE" if blocked else "RESEARCH_CANDIDATE",
        "direction": "WAIT" if blocked else direction,
        "blocked": blocked,
        "reasons": sorted(set(reasons)),
        "warnings": warnings,
        "market_class": market_class,
        "data_age_seconds": age,
        "signal_age_seconds": signal_age,
        "high_impact_events_in_blackout": matched_events,
        "signal_fingerprint": fingerprint,
        "execution": "research_only_no_orders_sent",
        "news_source": "user_supplied_calendar_only; no live news feed is connected",
        "broker_quote_verification": "not_available",
        "disclaimer": "Safety screening only. A pass does not establish predictive accuracy or profitability.",
    }
