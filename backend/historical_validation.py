"""Chronological, cost-aware walk-forward evaluation for OHLC strategy research.

This module consumes explicitly supplied candles. It does not fetch prices,
claim broker provenance, optimize parameters, or execute orders.
"""
from __future__ import annotations
import math
from datetime import datetime, timezone
from typing import Any

from strategy_engine import STRATEGIES, TIMEFRAMES, evaluate_strategies
from timeframe_catalog import TIMEFRAME_SECONDS


def _get(row: Any, key: str) -> float:
    value = row.get(key) if isinstance(row, dict) else getattr(row, key)
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("historical_non_finite_" + key)
    return value


def _timestamp(row: Any) -> int:
    value = row.get("timestamp") if isinstance(row, dict) else getattr(row, "timestamp")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError("historical_timestamp_required")
    if not float(value).is_integer():
        raise ValueError("historical_timestamp_must_be_integer_seconds")
    return int(value)


def _metrics(returns: list[float], cost_bps: float) -> dict[str, Any]:
    wins = [x for x in returns if x > 0]
    losses = [x for x in returns if x < 0]
    equity = peak = drawdown = 0.0
    for value in returns:
        equity += value
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    gross_profit, gross_loss = sum(wins), abs(sum(losses))
    return {
        "closed_trades": len(returns),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(len(wins) / len(returns), 6) if returns else None,
        "expectancy_bps": round(sum(returns) / len(returns), 6) if returns else None,
        "profit_factor": round(gross_profit / gross_loss, 6) if gross_loss else (None if not wins else "infinite"),
        "net_pnl_bps": round(sum(returns), 6),
        "max_drawdown_bps": round(drawdown, 6),
        "round_trip_cost_bps": cost_bps,
        "costs_included": True,
        "sample_sufficient_for_promotion": False,
    }


def walk_forward_evaluate(candles: list[Any], symbol: str, timeframe: str,
                          *, market: str = "forex", split_ratio: float = 0.6,
                          round_trip_cost_bps: float | None = None,
                          strategy_config: dict[str, Any] | None = None) -> dict[str, Any]:
    if timeframe not in TIMEFRAMES:
        raise ValueError("historical_unsupported_timeframe")
    if not isinstance(symbol, str) or not symbol.strip() or len(symbol) > 32:
        raise ValueError("historical_symbol_invalid")
    if market not in {"forex", "metals", "energies", "indices", "crypto"}:
        raise ValueError("historical_market_invalid")
    if not isinstance(split_ratio, (int, float)) or isinstance(split_ratio, bool) or not 0.5 <= split_ratio <= 0.85:
        raise ValueError("historical_split_ratio_must_be_0_5_to_0_85")
    if not isinstance(candles, list) or not 120 <= len(candles) <= 2000:
        raise ValueError("historical_requires_120_to_2000_candles")
    rows = []
    stamps = []
    for item in candles:
        row = {key: _get(item, key) for key in ("open", "high", "low", "close")}
        if min(row.values()) <= 0 or row["low"] > min(row["open"], row["close"]) or row["high"] < max(row["open"], row["close"]) or row["low"] > row["high"]:
            raise ValueError("historical_invalid_ohlc_geometry")
        volume = item.get("volume") if isinstance(item, dict) else getattr(item, "volume", None)
        if volume is not None:
            try:
                volume = float(volume)
            except (TypeError, ValueError):
                raise ValueError("historical_volume_invalid") from None
            if not math.isfinite(volume) or volume < 0:
                raise ValueError("historical_volume_invalid")
        rows.append(row)
        stamps.append(_timestamp(item))
    if any(b <= a for a, b in zip(stamps, stamps[1:])):
        raise ValueError("historical_timestamps_not_strictly_increasing")
    if round_trip_cost_bps is None:
        raise ValueError("historical_round_trip_cost_required")
    if isinstance(round_trip_cost_bps, bool) or not isinstance(round_trip_cost_bps, (int, float)) or not math.isfinite(round_trip_cost_bps) or not 0 <= round_trip_cost_bps <= 500:
        raise ValueError("historical_round_trip_cost_invalid")
    interval = TIMEFRAME_SECONDS[timeframe]
    timestamp_gaps = []
    for previous, current in zip(stamps, stamps[1:]):
        delta = current - previous
        if delta < interval * 0.9:
            raise ValueError("historical_timeframe_interval_mismatch")
        if delta > interval * 1.5:
            missing_intervals = max(1, int(round(delta / interval)) - 1)
            timestamp_gaps.append({
                "from_timestamp": previous,
                "to_timestamp": current,
                "elapsed_seconds": delta,
                "expected_interval_seconds": interval,
                "missing_intervals_estimate": missing_intervals,
            })
    split = int(len(rows) * float(split_ratio))
    if split < 60 or len(rows) - split < 30:
        raise ValueError("historical_insufficient_walk_forward_windows")

    outcomes = {key: [] for key in STRATEGIES}
    signals_seen = {key: 0 for key in STRATEGIES}
    # At each test bar, only earlier completed candles are supplied to the strategy.
    # Signal at i-1 is executed at bar i open and exited at that same bar close.
    for i in range(split, len(rows)):
        report = evaluate_strategies(rows[:i], timeframe, config=strategy_config, market=market)
        current = rows[i]
        gross_bps = (current["close"] / current["open"] - 1.0) * 10000.0
        if not math.isfinite(gross_bps):
            raise ValueError("historical_return_not_finite")
        for signal in report["strategy_signals"]:
            key = signal["strategy"]
            direction = signal["direction"]
            if direction not in {"BUY", "SELL"}:
                continue
            signals_seen[key] += 1
            signed = gross_bps if direction == "BUY" else -gross_bps
            outcomes[key].append(signed - float(round_trip_cost_bps))

    results = []
    for key in STRATEGIES:
        metrics = _metrics(outcomes[key], float(round_trip_cost_bps))
        results.append({"strategy_key": key, "signals_observed": signals_seen[key], **metrics})
    return {
        "symbol": symbol.strip().upper(),
        "market": market,
        "timeframe": timeframe,
        "validation": "chronological_walk_forward_holdout",
        "data_provenance": "caller_supplied_ohlc_not_broker_verified",
        "data_is_synthetic": False,
        "total_bars": len(rows),
        "warmup_bars": split,
        "out_of_sample_bars": len(rows) - split,
        "test_start_timestamp": stamps[split],
        "test_end_timestamp": stamps[-1],
        "data_quality": {
            "timestamp_order": "strictly_increasing",
            "expected_interval_seconds": interval,
            "gap_count": len(timestamp_gaps),
            "estimated_missing_intervals": sum(item["missing_intervals_estimate"] for item in timestamp_gaps),
            "timestamp_gaps": timestamp_gaps[:100],
            "gaps_may_reflect_market_closures": market in {"forex", "metals", "energies", "indices"},
            "promotion_blocked": True,
        },
        "round_trip_cost_bps": float(round_trip_cost_bps),
        "results": results,
        "execution": "research_only_no_orders_sent",
        "live_eligible": False,
        "promotion_eligible": False,
        "limitations": [
            "OHLC source and completeness are not independently verified by this endpoint",
            "single-bar open-to-close holding horizon; no intrabar stop/target simulation",
            "round-trip cost is a caller-supplied estimate, not a broker fill reconciliation",
            "walk-forward statistics alone do not approve a strategy for Real",
        ],
    }
