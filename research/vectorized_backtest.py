"""Vectorized, research-only position-series evaluator inspired by vectorbt.

Positions are selected before each corresponding bar return is realized. This module
never reads broker data, emits signals, mutates configuration, or sends orders.
"""
from __future__ import annotations

import math
from typing import Iterable

import numpy as np


def evaluate_position_series(
    asset_returns: Iterable[float], positions: Iterable[float], *,
    round_trip_cost_bps: float,
) -> dict:
    """Evaluate a bounded position series with turnover-based costs and drawdown."""
    returns = np.asarray(list(asset_returns), dtype=float)
    weights = np.asarray(list(positions), dtype=float)
    if returns.ndim != 1 or weights.ndim != 1 or len(returns) == 0 or len(returns) != len(weights):
        raise ValueError("returns_and_positions_must_be_equal_non_empty_series")
    if not np.isfinite(returns).all() or not np.isfinite(weights).all():
        raise ValueError("returns_and_positions_must_be_finite")
    if (weights < -1.0).any() or (weights > 1.0).any():
        raise ValueError("positions_must_be_between_minus_one_and_one")
    if (returns < -1.0).any():
        raise ValueError("bar_returns_cannot_lose_more_than_total_equity")
    if (isinstance(round_trip_cost_bps, bool) or not isinstance(round_trip_cost_bps, (int, float))
            or not math.isfinite(float(round_trip_cost_bps)) or not 0 <= float(round_trip_cost_bps) <= 500):
        raise ValueError("round_trip_cost_bps_must_be_finite_between_0_and_500")

    previous = np.concatenate((np.array([0.0]), weights[:-1]))
    turnover = np.abs(weights - previous)
    costs = turnover * (float(round_trip_cost_bps) / 2.0 / 10000.0)
    net_returns = weights * returns - costs
    if (net_returns <= -1.0).any():
        raise ValueError("net_bar_return_would_erase_equity")
    equity = np.cumprod(1.0 + net_returns)
    peaks = np.maximum.accumulate(np.concatenate((np.array([1.0]), equity)))[1:]
    drawdowns = equity / peaks - 1.0
    return {
        "bars": int(len(returns)),
        "turnover": round(float(turnover.sum()), 8),
        "position_changes": int(np.count_nonzero(turnover > 1e-12)),
        "total_cost_bps": round(float(turnover.sum() * float(round_trip_cost_bps) / 2.0), 6),
        "total_return_pct": round(float((equity[-1] - 1.0) * 100.0), 8),
        "max_drawdown_pct": round(float(drawdowns.min() * 100.0), 8),
        "orders_sent": False,
        "execution": "research_only",
        "position_timing": "position_at_bar_open_applied_to_same_bar_return",
    }
