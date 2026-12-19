"""Statistics for the news experiment.

The unit is R: one trade's result divided by the distance it risked. Arms trade different
numbers of trades, and their trades are correlated because they share signals and weeks,
so the interval is a cluster bootstrap over calendar weeks, not a naive t-test over
independent trades.
"""
from __future__ import annotations

import datetime as dt
import random
from typing import Callable

RESAMPLES = 10_000
SEED = 20261219
CONFIDENCE = 0.95


def _week(trade: dict) -> str:
    stamp = dt.datetime.fromisoformat(trade["entry_time"].replace("Z", "+00:00"))
    year, week, _ = stamp.isocalendar()
    return f"{year}-W{week:02d}"


def summary(trades: list[dict]) -> dict:
    values = [float(trade["r"]) for trade in trades]
    if not values:
        return {"trades": 0, "mean_r": None, "total_r": 0.0, "win_rate": None,
                "avg_win_r": None, "avg_loss_r": None, "profit_factor": None,
                "exit_reasons": {}}
    wins = [v for v in values if v > 0]
    losses = [v for v in values if v < 0]
    reasons: dict[str, int] = {}
    for trade in trades:
        reasons[trade["exit_reason"]] = reasons.get(trade["exit_reason"], 0) + 1
    return {
        "trades": len(values),
        "mean_r": round(sum(values) / len(values), 6),
        "total_r": round(sum(values), 6),
        "win_rate": round(len(wins) / len(values), 4),
        "avg_win_r": round(sum(wins) / len(wins), 4) if wins else None,
        "avg_loss_r": round(sum(losses) / len(losses), 4) if losses else None,
        "profit_factor": round(sum(wins) / abs(sum(losses)), 4) if losses else None,
        "exit_reasons": reasons,
    }


def cluster_bootstrap(trades_a: list[dict], trades_b: list[dict],
                      resamples: int = RESAMPLES, seed: int = SEED,
                      confidence: float = CONFIDENCE) -> dict:
    """Bootstrap the difference in mean R between two arms, resampling weeks.

    Each resample draws weeks with replacement and recomputes each arm's mean over the
    trades that fall in the drawn weeks. An arm with no trades in a resample is skipped
    for that resample, which is recorded in `empty_resamples`.
    """
    weeks_a: dict[str, list[float]] = {}
    weeks_b: dict[str, list[float]] = {}
    for trade in trades_a:
        weeks_a.setdefault(_week(trade), []).append(float(trade["r"]))
    for trade in trades_b:
        weeks_b.setdefault(_week(trade), []).append(float(trade["r"]))
    universe = sorted(set(weeks_a) | set(weeks_b))
    if not universe:
        return {"diff": None, "low": None, "high": None, "note": "no_trades"}
    rng = random.Random(seed)
    diffs: list[float] = []
    empty = 0
    for _ in range(resamples):
        sample = [universe[rng.randrange(len(universe))] for _ in universe]
        values_a = [v for week in sample for v in weeks_a.get(week, [])]
        values_b = [v for week in sample for v in weeks_b.get(week, [])]
        if not values_a or not values_b:
            empty += 1
            continue
        diffs.append(sum(values_b) / len(values_b) - sum(values_a) / len(values_a))
    if not diffs:
        return {"diff": None, "low": None, "high": None, "note": "no_overlap"}
    diffs.sort()
    alpha = (1.0 - confidence) / 2.0
    low = diffs[int(alpha * (len(diffs) - 1))]
    high = diffs[int((1.0 - alpha) * (len(diffs) - 1))]
    point = (sum(float(t["r"]) for t in trades_b) / len(trades_b)
             - sum(float(t["r"]) for t in trades_a) / len(trades_a))
    return {
        "diff": round(point, 6),
        "low": round(low, 6),
        "high": round(high, 6),
        "confidence": confidence,
        "resamples": resamples,
        "empty_resamples": empty,
    }


def decision(arm_stats: dict, c_minus_a: dict, c_minus_b: dict,
             c_a_threshold: float = 0.05, c_b_threshold: float = 0.02) -> dict:
    """Apply the pre-registered conditions, and nothing else."""
    beats_a = bool(c_minus_a.get("diff") is not None and c_minus_a["diff"] >= c_a_threshold
                   and c_minus_a["low"] is not None and c_minus_a["low"] > 0)
    beats_b = bool(c_minus_b.get("diff") is not None and c_minus_b["diff"] >= c_b_threshold
                   and c_minus_b["low"] is not None and c_minus_b["low"] > 0)
    if beats_a and beats_b:
        verdict = "pass"
    elif beats_b and not beats_a:
        verdict = "partial_model_beats_filter_but_not_rules"
    else:
        verdict = "fail"
    return {
        "pass": beats_a and beats_b,
        "c_beats_a_by_0_05R_with_interval_excluding_zero": beats_a,
        "c_beats_b_by_0_02R_with_interval_excluding_zero": beats_b,
        "verdict": verdict,
        "thresholds": {"c_minus_a": c_a_threshold, "c_minus_b": c_b_threshold},
        "arms": arm_stats,
    }
