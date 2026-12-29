"""Single-engine decision policy: one forecast, one direction, no consensus to average.

Until 2026-12-20 this module fused eight forecasts and six strategy families. The owner
removed seven engines and every strategy family and kept chronos_3_mini, so the policy is
now explicit rather than a shrunken version of the old one:

* The engine produces the direction. Nothing else votes, so nothing else can agree or
  disagree with it.
* The dispersion veto is gone rather than kept as a check that always passes. Comparing
  the spread of one forecast against itself measured nothing; leaving it in place would
  have read as a check that passed when it was never able to fail.
* The market-regime condition stays, because it is a property of the candles rather than
  of the engine inventory, and it is computed here from the same OHLC window the engine
  was given.
* The report must be one complete chronos_3_mini run. A report that names any other
  engine, more than one engine, or an incomplete run is refused, not degraded to WAIT
  with a plausible-looking reason.

The result is research evidence. It is not a calibrated probability, and it can never
authorize an order by itself.
"""
from __future__ import annotations

import math
from typing import Any

from timeframe_catalog import TIMEFRAMES

DIRECTIONS = {"BUY", "SELL"}
APPROVED_ENGINE_IDS = {"chronos_3_mini"}
REQUIRED_ENGINE_COUNT = 1
APPROVED_REGIMES = {"trend", "range"}
REGIME_THRESHOLDS = {
    "high_volatility_atr_pct": 0.02,
    "trend_strength": 0.65,
    "range_strength": 0.20,
    "range_bollinger_width_pct": 0.025,
}


def _close(candle: Any, key: str) -> float:
    value = candle.get(key) if isinstance(candle, dict) else getattr(candle, key)
    return float(value)


def _ema(values: list[float], period: int) -> float:
    alpha = 2.0 / (period + 1.0)
    output = values[0]
    for value in values[1:]:
        output = alpha * value + (1 - alpha) * output
    return output


def classify_market(candles: list[Any], minimum_history: int = 60) -> dict[str, Any]:
    """Market regime and ATR from the same OHLC window the engine saw.

    This is the condition the strategy layer used to supply. It is computed here so the
    policy does not depend on a module that no longer exists, and the thresholds are the
    ones the removed strategy layer used, kept identical on purpose: changing them while
    removing the strategies would have changed the decision rule by accident.
    """
    if len(candles) < minimum_history:
        raise ValueError("insufficient_history_for_market_regime")
    closes = [_close(candle, "close") for candle in candles]
    highs = [_close(candle, "high") for candle in candles]
    lows = [_close(candle, "low") for candle in candles]
    if min(closes) <= 0 or min(highs) <= 0 or min(lows) <= 0:
        raise ValueError("non_positive_ohlc_price")
    true_ranges = []
    for index, close in enumerate(closes):
        previous = closes[index - 1] if index else close
        true_ranges.append(max(highs[index] - lows[index],
                               abs(highs[index] - previous),
                               abs(lows[index] - previous)))
    atr = sum(true_ranges[-14:]) / 14
    last = closes[-1]
    if atr <= 0:
        raise ValueError("invalid_atr")
    atr_pct = atr / last
    window = closes[-20:]
    mean20 = sum(window) / 20
    standard_deviation = math.sqrt(sum((value - mean20) ** 2 for value in window) / 20)
    bollinger_width_pct = (4 * standard_deviation) / max(abs(mean20), 1e-12)
    trend_strength = abs(_ema(closes, 20) - _ema(closes, 50)) / atr
    if atr_pct > REGIME_THRESHOLDS["high_volatility_atr_pct"]:
        regime = "high_volatility"
    elif trend_strength >= REGIME_THRESHOLDS["trend_strength"]:
        regime = "trend"
    elif (trend_strength <= REGIME_THRESHOLDS["range_strength"]
          and bollinger_width_pct < REGIME_THRESHOLDS["range_bollinger_width_pct"]):
        regime = "range"
    else:
        regime = "transition"
    return {"market_regime": regime, "atr": atr, "atr_pct": atr_pct,
            "trend_strength": trend_strength, "bollinger_width_pct": bollinger_width_pct,
            "reference_price": last}


def _engine_inventory(engine_report: dict[str, Any]) -> tuple[list[dict[str, Any]], str | None]:
    """The one engine row, or the reason this report is not a single-engine pass."""
    if engine_report.get("live_eligible") is not False:
        return [], "engine_report_must_be_research_only"
    if engine_report.get("execution") != "research_only_no_orders_sent":
        return [], "engine_report_must_be_research_only"
    rows = engine_report.get("engines")
    if not isinstance(rows, list) or len(rows) != REQUIRED_ENGINE_COUNT:
        return [], "single_engine_report_requires_exactly_one_engine_row"
    row = rows[0]
    if not isinstance(row, dict):
        return [], "single_engine_row_invalid"
    if row.get("engine_id") not in APPROVED_ENGINE_IDS:
        return [], "unapproved_engine_in_single_engine_report"
    active = engine_report.get("active_engine_ids", [row.get("engine_id")])
    if not isinstance(active, list) or list(active) != [row.get("engine_id")]:
        return [], "single_engine_inventory_mismatch"
    if engine_report.get("engine_count", REQUIRED_ENGINE_COUNT) != REQUIRED_ENGINE_COUNT:
        return [], "single_engine_inventory_mismatch"
    if engine_report.get("engines_succeeded") != REQUIRED_ENGINE_COUNT:
        return [], "single_engine_inventory_mismatch"
    if engine_report.get("complete") is not True or engine_report.get("failures"):
        return [], "single_engine_run_incomplete"
    return [row], None


def fuse_research_decisions(engine_report: dict[str, Any],
                            market_context: dict[str, Any],
                            allow_transition: bool = False) -> dict[str, Any]:
    """Turn one engine forecast plus the market regime into a research direction.

    Fails closed: anything other than one complete chronos_3_mini pass produces WAIT with
    the reason recorded, never a direction built from a partial or foreign report.

    `allow_transition` lets a caller on the demo data run take the engine's direction in a
    transitional market. It is off by default, so the production rule is unchanged: the
    regime filter exists because the two regimes it rejects are where the measured hit rate
    was worst, and a data run that never sees them cannot measure that.
    """
    rows, inventory_error = _engine_inventory(engine_report or {})
    engine_direction = str((engine_report or {}).get("research_direction", "WAIT")).upper()
    regime = str((market_context or {}).get("market_regime", "unknown")).lower()
    approved = APPROVED_REGIMES | ({"transition"} if allow_transition else set())
    blockers: list[str] = []
    if inventory_error:
        blockers.append(inventory_error)
    if engine_direction not in DIRECTIONS:
        blockers.append("engine_direction_not_actionable")
    if regime not in approved:
        # The regime travels with the blocker: "not approved" without the value left no way to
        # tell a genuine volatility exclusion from a classifier that returned "unknown", and
        # that answer is the whole difference between a risk rule and a data gap.
        blockers.append("market_regime_not_approved_for_research_consensus:" + regime[:32])
    consensus = engine_direction if not blockers else "WAIT"
    row = rows[0] if rows else {}
    return {
        "direction": consensus,
        "consensus_status": ("single_engine_signal" if consensus in DIRECTIONS else "blocked_wait"),
        "policy": ("single_engine_direction_with_market_regime"
                   + ("_and_transition" if allow_transition else "")),
        "engine_direction": engine_direction,
        "engine_id": row.get("engine_id"),
        "engine_count": len(rows),
        "engine_complete": engine_report.get("complete") is True if engine_report else False,
        "engine_return_pct": engine_report.get("median_return_pct") if engine_report else None,
        "market_regime": regime,
        "blockers": blockers,
        "live_eligible": False,
        "execution": "research_only_no_orders_sent",
        "warning": ("One engine's direction, filtered by market regime, is research "
                    "evidence only: not a calibrated probability and not proof of "
                    "profitability."),
    }


def build_signal_candidate(consensus: dict[str, Any], *, instrument: str,
                           timeframe: str, candle_timestamp: int,
                           reference_price: float, engine_return_pct: Any,
                           atr: Any) -> dict[str, Any]:
    """Build a deterministic, non-executable signal record from a single-engine pass.

    This deliberately does not calculate position size, stop/target, risk approval,
    broker payloads, or an execution authorization.
    """
    import hashlib
    import re

    direction = str(consensus.get("direction", "WAIT")).upper()
    if direction not in DIRECTIONS or consensus.get("live_eligible") is not False:
        raise ValueError("candidate_requires_aligned_non_executable_consensus")
    if consensus.get("engine_count") != REQUIRED_ENGINE_COUNT:
        raise ValueError("candidate_requires_single_engine_consensus")
    if not isinstance(instrument, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,11}", instrument):
        raise ValueError("invalid_candidate_instrument")
    if timeframe not in TIMEFRAMES:
        raise ValueError("invalid_candidate_timeframe")
    if not isinstance(candle_timestamp, int) or candle_timestamp <= 0:
        raise ValueError("invalid_candidate_candle_timestamp")
    price = float(reference_price)
    atr_value = float(atr)
    forecast = float(engine_return_pct)
    if not all(math.isfinite(value) and value > 0 for value in (price, atr_value)):
        raise ValueError("invalid_candidate_market_values")
    if not math.isfinite(forecast):
        raise ValueError("invalid_candidate_engine_forecast")
    identity = "|".join((instrument.upper(), timeframe, str(candle_timestamp),
                         direction, format(price, ".12g"), format(forecast, ".8g")))
    candidate_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]
    return {
        "candidate_id": candidate_id,
        "instrument": instrument.upper(),
        "timeframe": timeframe,
        "candle_timestamp": candle_timestamp,
        "direction": direction,
        "reference_price": price,
        "engine_id": consensus.get("engine_id"),
        "engine_count": REQUIRED_ENGINE_COUNT,
        "engine_return_pct": forecast,
        "market_regime": consensus.get("market_regime"),
        "strategy_atr": atr_value,
        "status": "signal_only_not_an_order",
        "risk_gate": "deferred",
        "broker_execution": "deferred",
        "orders_sent": False,
    }
