"""Pure risk and market-regime research helpers.

This module has no broker execution, paper-trading journal, or binary-payout
workflow. Exness order safety is enforced by the dedicated execution gates.
"""
from __future__ import annotations

import math
import random


def classify_regime(candles):
    closes = [float(c.close) for c in candles]
    if len(closes) < 60:
        return {"regime": "unstable", "reason": "need_at_least_60_candles"}

    def ema(values, period):
        alpha = 2 / (period + 1)
        output = values[0]
        for value in values[1:]:
            output = alpha * value + (1 - alpha) * output
        return output

    true_ranges = []
    for index, candle in enumerate(candles):
        previous = closes[index - 1] if index else closes[index]
        true_ranges.append(max(
            candle.high - candle.low,
            abs(candle.high - previous),
            abs(candle.low - previous),
        ))
    atr = sum(true_ranges[-14:]) / 14
    relative_atr = atr / max(abs(closes[-1]), 1e-12)
    window = closes[-20:]
    mean = sum(window) / 20
    standard_deviation = (sum((value - mean) ** 2 for value in window) / 20) ** 0.5
    bollinger_width = 4 * standard_deviation / max(abs(mean), 1e-12)
    trend_strength = abs(ema(closes, 20) - ema(closes, 50)) / max(atr, 1e-12)

    if relative_atr > 0.03 or bollinger_width > 0.12:
        regime = "high_volatility"
    elif trend_strength > 0.7:
        regime = "trend"
    elif trend_strength < 0.18 and bollinger_width < 0.025:
        regime = "range"
    else:
        regime = "unstable"
    return {
        "regime": regime,
        "atr_14": atr,
        "atr_relative": relative_atr,
        "bollinger_width_20": bollinger_width,
        "ema20_50_distance_atr": trend_strength,
    }


def risk_decision(day_pnl: float, loss_streak: int, trades_today: int,
                  daily_loss_limit: float, max_loss_streak: int, max_trades: int):
    values = [day_pnl, daily_loss_limit]
    if not all(math.isfinite(float(value)) for value in values):
        raise ValueError("risk values must be finite")
    if daily_loss_limit <= 0 or min(loss_streak, trades_today, max_loss_streak, max_trades) < 0:
        raise ValueError("invalid risk limits")
    reasons = []
    if day_pnl <= -abs(daily_loss_limit):
        reasons.append("daily_loss_limit_reached")
    if max_loss_streak and loss_streak >= max_loss_streak:
        reasons.append("max_consecutive_losses_reached")
    if max_trades and trades_today >= max_trades:
        reasons.append("max_trades_reached")
    return {
        "trading_allowed": not reasons,
        "decision": "ALLOW" if not reasons else "STOP_TRADING",
        "reasons": reasons,
        "martingale": "disabled",
    }


def monte_carlo_risk(returns: list[float], starting_balance: float = 1000,
                     simulations: int = 1000, trades_per_path: int | None = None,
                     seed: int = 42):
    if not returns or len(returns) > 10000 or any(not math.isfinite(value) for value in returns):
        raise ValueError("provide 1..10000 finite trade returns")
    if starting_balance <= 0 or not math.isfinite(starting_balance):
        raise ValueError("starting_balance must be positive")
    if not 100 <= simulations <= 10000:
        raise ValueError("simulations must be 100..10000")
    count = trades_per_path or len(returns)
    if not 1 <= count <= 10000:
        raise ValueError("trades_per_path must be 1..10000")

    rng = random.Random(seed)
    drawdowns = []
    finals = []
    streaks = []
    for _ in range(simulations):
        balance = peak = starting_balance
        drawdown = 0
        streak = maximum_streak = 0
        for _ in range(count):
            result = returns[rng.randrange(len(returns))]
            balance += result
            peak = max(peak, balance)
            if peak > 0:
                drawdown = max(drawdown, (peak - balance) / peak)
            streak = streak + 1 if result < 0 else 0
            maximum_streak = max(maximum_streak, streak)
        finals.append(balance)
        drawdowns.append(drawdown * 100)
        streaks.append(maximum_streak)

    def percentile(values, probability):
        values = sorted(values)
        index = (len(values) - 1) * probability
        lower = int(index)
        upper = min(lower + 1, len(values) - 1)
        return values[lower] * (upper - index) + values[upper] * (index - lower)

    return {
        "simulations": simulations,
        "trades_per_path": count,
        "ending_balance_percentiles": {
            "p05": round(percentile(finals, 0.05), 2),
            "p50": round(percentile(finals, 0.5), 2),
            "p95": round(percentile(finals, 0.95), 2),
        },
        "max_drawdown_pct_percentiles": {
            "p50": round(percentile(drawdowns, 0.5), 2),
            "p95": round(percentile(drawdowns, 0.95), 2),
        },
        "max_loss_streak_p95": round(percentile(streaks, 0.95), 2),
        "probability_below_start_pct": round(
            100 * sum(value < starting_balance for value in finals) / simulations, 2
        ),
        "warning": "Bootstrap stress test of supplied returns; not a forecast and does not correct selection bias or market regime changes.",
    }
