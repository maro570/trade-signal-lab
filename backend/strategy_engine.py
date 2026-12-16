"""Regime-aware strategy research layer for the Exness-only project.

This module emits transparent OHLC strategy candidates. It is deliberately
broker-independent and research-only: it does not call legacy analyze(),
load foundation models, or place orders. The eight-model ensemble must validate
these candidates before any future execution integration.
"""
from __future__ import annotations

import math
from typing import Any

from timeframe_catalog import TIMEFRAMES as SUPPORTED_TIMEFRAMES

TIMEFRAMES = set(SUPPORTED_TIMEFRAMES)
STRATEGIES = (
    "ema_directional_efficiency_trend",
    "donchian_atr_breakout",
    "bollinger_rsi_mean_reversion",
    "macd_roc_momentum",
    "volatility_expansion",
    "liquidity_sweep_reversal",
)

# One strategy is the sole representative of each independent voting family.
# Keep this one-to-one: correlated indicators inside a family are evidence,
# not additional votes.
STRATEGY_FAMILY_BY_KEY = {
    "ema_directional_efficiency_trend": "trend_following",
    "donchian_atr_breakout": "channel_breakout",
    "bollinger_rsi_mean_reversion": "mean_reversion",
    "macd_roc_momentum": "momentum",
    "volatility_expansion": "volatility_expansion",
    "liquidity_sweep_reversal": "liquidity_reversal",
}
if set(STRATEGY_FAMILY_BY_KEY) != set(STRATEGIES) or len(set(STRATEGY_FAMILY_BY_KEY.values())) != len(STRATEGIES):
    raise RuntimeError("strategy_family_mapping_must_be_one_to_one")


def _value(candle: Any, key: str) -> float:
    value = candle.get(key) if isinstance(candle, dict) else getattr(candle, key)
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("non_finite_ohlc")
    return value


def _ema_series(values: list[float], period: int) -> list[float]:
    alpha = 2.0 / (period + 1.0)
    result = [values[0]]
    for value in values[1:]:
        result.append(alpha * value + (1.0 - alpha) * result[-1])
    return result


def _ema(values: list[float], period: int) -> float:
    return _ema_series(values, period)[-1]


def _rsi(values: list[float], period: int = 14) -> float:
    changes = [b - a for a, b in zip(values[-period-1:], values[-period:])]
    gains = sum(max(x, 0.0) for x in changes) / period
    losses = sum(max(-x, 0.0) for x in changes) / period
    if losses == 0:
        return 100.0 if gains else 50.0
    return 100.0 - 100.0 / (1.0 + gains / losses)


def _atr(rows: list[dict[str, float]], period: int = 14) -> float:
    trs = []
    for i, row in enumerate(rows):
        previous = rows[i - 1]["close"] if i else row["close"]
        trs.append(max(row["high"] - row["low"],
                       abs(row["high"] - previous),
                       abs(row["low"] - previous)))
    return sum(trs[-period:]) / period


def evaluate_strategies(candles, timeframe: str, min_history: int = 60,
                        config: dict[str, Any] | None = None, market: str = "forex") -> dict[str, Any]:
    """Evaluate six complementary strategy families using past OHLC only.

    Scores are rule-confluence points, never probabilities. A WAIT result is
    expected when strategies disagree, market regime is unclear, or volatility
    is excessive. No strategy is promoted based on in-sample performance.
    """
    if timeframe not in TIMEFRAMES:
        raise ValueError("unsupported_timeframe")
    if not min_history <= len(candles) <= 5000:
        raise ValueError("insufficient_or_excessive_history")
    rows = []
    for candle in candles:
        row = {key: _value(candle, key) for key in ("open", "high", "low", "close")}
        if row["low"] > min(row["open"], row["close"]) or row["high"] < max(row["open"], row["close"]) or row["low"] > row["high"]:
            raise ValueError("invalid_ohlc_geometry")
        if min(row.values()) <= 0:
            raise ValueError("non_positive_ohlc_price")
        rows.append(row)

    closes = [x["close"] for x in rows]
    last = rows[-1]
    atr = _atr(rows)
    if atr <= 0 or last["close"] <= 0:
        raise ValueError("invalid_atr_or_price")
    atr_pct = atr / last["close"]
    ema20, ema50 = _ema(closes, 20), _ema(closes, 50)
    mean20 = sum(closes[-20:]) / 20
    variance = sum((x - mean20) ** 2 for x in closes[-20:]) / 20
    std20 = math.sqrt(variance)
    bb_upper, bb_lower = mean20 + 2 * std20, mean20 - 2 * std20
    trend_strength = abs(ema20 - ema50) / atr
    if atr_pct > 0.02:
        regime = "high_volatility"
    elif trend_strength >= 0.65:
        regime = "trend"
    elif trend_strength <= 0.20 and (bb_upper - bb_lower) / last["close"] < 0.025:
        regime = "range"
    else:
        regime = "transition"

    signals: list[dict[str, Any]] = []

    def add(name: str, side: str | None, reason: str, strength: int):
        signals.append({"strategy": name, "family": STRATEGY_FAMILY_BY_KEY[name],
                        "direction": side or "WAIT",
                        "strength": strength if side else 0, "reason": reason})

    # 1. Trend-following: EMA alignment with close-to-close directional efficiency (not ADX).
    efficiency = abs(closes[-1] - closes[-15]) / max(sum(abs(b-a) for a,b in zip(closes[-15:], closes[-14:])), atr)
    trend_side = "BUY" if ema20 > ema50 and closes[-1] > ema20 else "SELL" if ema20 < ema50 and closes[-1] < ema20 else None
    add("ema_directional_efficiency_trend", trend_side if regime == "trend" and efficiency >= 0.35 else None,
        "EMA20/EMA50 alignment with directional-efficiency filter", 2)

    # 2. Donchian breakout: close beyond the prior 20-bar channel.
    prior = rows[-21:-1]
    upper, lower = max(x["high"] for x in prior), min(x["low"] for x in prior)
    breakout = "BUY" if last["close"] > upper + 0.05 * atr else "SELL" if last["close"] < lower - 0.05 * atr else None
    add("donchian_atr_breakout", breakout if regime in {"trend", "transition"} else None,
        "Close outside prior 20-candle Donchian range with ATR buffer", 2)

    # 3. Mean reversion: only in a quiet range; never fade a strong trend.
    rsi = _rsi(closes)
    reversion = "BUY" if last["close"] < bb_lower and rsi < 32 else "SELL" if last["close"] > bb_upper and rsi > 68 else None
    add("bollinger_rsi_mean_reversion", reversion if regime == "range" else None,
        "Bollinger outer-band excursion confirmed by RSI; range regime required", 2)

    # 4. Momentum: MACD histogram direction with short ROC agreement.
    macd_fast = _ema_series(closes, 12)
    macd_slow = _ema_series(closes, 26)
    macd_history = [fast - slow for fast, slow in zip(macd_fast, macd_slow)]
    macd_line = macd_history[-1]
    signal_line = _ema(macd_history, 9)
    roc = closes[-1] / closes[-6] - 1.0
    momentum = "BUY" if macd_line > signal_line and roc > 0 else "SELL" if macd_line < signal_line and roc < 0 else None
    add("macd_roc_momentum", momentum if regime in {"trend", "transition"} else None,
        "MACD signal agreement with five-candle rate of change", 1)

    # 5. Volatility expansion: an expansion candle, judged on its own.
    # It used to reuse the Donchian result, so it could only ever fire together with
    # channel_breakout and in the same direction: a stricter copy of that family, not an
    # independent vote. The direction now comes from where the expansion candle closes
    # inside its own range, which needs no channel and no other family.
    recent_range = last["high"] - last["low"]
    prior_ranges = [x["high"] - x["low"] for x in rows[-15:-1]]
    expansion = recent_range > 1.5 * (sum(prior_ranges) / len(prior_ranges))
    close_position = ((last["close"] - last["low"]) / recent_range) if recent_range > 0 else 0.5
    expansion_side = "BUY" if close_position >= 0.7 else "SELL" if close_position <= 0.3 else None
    add("volatility_expansion", expansion_side if expansion and atr_pct <= 0.02 else None,
        "Candle range expands above the recent mean and closes at one extreme of its own range", 2)

    # 6. Liquidity sweep: wick through prior swing then close back inside.
    sweep_low = last["low"] < lower and last["close"] > lower and (min(last["open"], last["close"]) - last["low"]) > 0.35 * atr
    sweep_high = last["high"] > upper and last["close"] < upper and (last["high"] - max(last["open"], last["close"])) > 0.35 * atr
    sweep = "BUY" if sweep_low else "SELL" if sweep_high else None
    add("liquidity_sweep_reversal", sweep if regime in {"range", "transition"} else None,
        "OHLC-only proxy: prior 20-candle extreme swept by wick and reclaimed by close; not order-book liquidity data", 1)

    # Apply server-saved strategy controls to research output only.
    settings = config or {
        "global": {"minimum_agreement": 0.67, "minimum_weighted_score": 3.0},
        "strategies": {key: {"enabled": True, "weight": 1.0, "markets": ["forex", "metals"],
            "regimes": ["trend", "range"], "timeframes": list(TIMEFRAMES),
            "minimum_strength": 1} for key in STRATEGIES},
    }
    global_settings = settings.get("global", {})
    strategy_settings = settings.get("strategies", {})
    family_votes: dict[str, dict[str, Any]] = {}
    for item in signals:
        family = item["family"]
        if family in family_votes:
            raise ValueError("strategy_family_duplicate_vote")
        rule = strategy_settings.get(item["strategy"], {})
        enabled = bool(rule.get("enabled", True))
        applicable = (market in rule.get("markets", [market])
                      and regime in rule.get("regimes", [regime])
                      and timeframe in rule.get("timeframes", [timeframe]))
        if not enabled or not applicable or item["strength"] < int(rule.get("minimum_strength", 1)):
            item["enabled"] = enabled
            item["applicable"] = applicable
            item["weighted_strength"] = 0.0
            item["direction"] = "WAIT"
            item["strength"] = 0
            family_votes[item["family"]] = {"direction": "WAIT", "weighted_strength": 0.0}
            continue
        weight = float(rule.get("weight", 1.0))
        if weight <= 0:
            item["enabled"] = True
            item["applicable"] = True
            item["weight"] = 0.0
            item["weighted_strength"] = 0.0
            item["direction"] = "WAIT"
            item["strength"] = 0
            family_votes[item["family"]] = {"direction": "WAIT", "weighted_strength": 0.0}
            continue
        weighted = float(item["strength"]) * weight
        item["enabled"] = True
        item["applicable"] = True
        item["weight"] = weight
        item["weighted_strength"] = round(weighted, 6)
        family_votes[family] = {"direction": item["direction"],
                                "weighted_strength": round(weighted, 6)}
    if set(family_votes) != set(STRATEGY_FAMILY_BY_KEY.values()):
        raise ValueError("strategy_family_vote_set_incomplete")
    votes = {
        side: round(sum(float(vote["weighted_strength"]) for vote in family_votes.values()
                        if vote["direction"] == side), 6)
        for side in ("BUY", "SELL")
    }
    direction = "BUY" if votes["BUY"] > votes["SELL"] else "SELL" if votes["SELL"] > votes["BUY"] else "WAIT"
    total = votes["BUY"] + votes["SELL"]
    agreement = max(votes.values()) / total if total else 0.0
    minimum_score = float(global_settings.get("minimum_weighted_score", 3.0))
    minimum_agreement = float(global_settings.get("minimum_agreement", 0.67))
    if regime in {"high_volatility", "transition"} or total < minimum_score or agreement < minimum_agreement:
        direction = "WAIT"
    return {
        "timeframe": timeframe,
        "market_regime": regime,
        "atr": round(atr, 10),
        "atr_pct": round(atr_pct * 100, 6),
        "rsi_14": round(rsi, 4),
        "ema_20": round(ema20, 10),
        "ema_50": round(ema50, 10),
        "strategy_signals": signals,
        "family_vote_count": len(family_votes),
        "family_votes": family_votes,
        "votes": votes,
        "agreement_ratio": round(agreement, 4),
        "direction": direction,
        "score": max(votes.values()) if direction != "WAIT" else 0,
        "score_interpretation": "rule_confluence_points_not_probability",
        "execution": "research_only",
        "live_eligible": False,
        "requires_eight_engine_validation": True,
    }
