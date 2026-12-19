"""Whether an engine has earned the right to trade one instrument on one timeframe.

The bar is pre-registered in docs/CALIBRATION_GATE.md, and every constant below is quoted
from that document. Moving one is a decision for the owner of the account, taken in the
open, because the whole point of writing the bar down first is that it cannot be fitted to
the answer later.

The gate answers one question: does this engine's realised hit rate on this cell clear the
break-even rate that this cell's own measured cost implies, by more than chance would? It
blocks. It never creates an entry, never sizes one and never changes a direction.
"""
from __future__ import annotations

import math
import os
import time
from typing import Any

import forecast_monitor

# --- The pre-registered bar. Do not tune these to make the app trade sooner. -------------
MIN_EFFECTIVE_OBSERVATIONS = 1314
FAMILY_WISE_ERROR = 0.05
CELLS = 18                       # 6 instruments x 3 timeframes
PER_CELL_ALPHA = FAMILY_WISE_ERROR / CELLS
WINDOW_DAYS = 365
HORIZON_CANDLES = 3              # the horizon the decision is made on

# --- States. Both blocked states block; they mean different things. ---------------------
ALLOWED = "allowed"
INSUFFICIENT_EVIDENCE = "insufficient_evidence"
STATISTICALLY_REJECTED = "statistically_rejected"
NO_COST_MEASUREMENT = "no_cost_measurement"
NO_OBSERVATIONS = "no_observations"


def break_even_hit_rate(cost_r: float, win_r: float = 1.0, loss_r: float = 1.0) -> float:
    """The hit rate at which the average trade is worth exactly its cost.

    With a win of +1R and a loss of -1R gross and cost `c` in R taken on every trade,
    E[R] = p(1-c) - (1-p)(1+c) = 2p - 1 - c, so break-even is (1+c)/2. Asymmetric outcomes
    use (L + c) / (W + L).
    """
    cost = float(cost_r)
    win = float(win_r)
    loss = float(loss_r)
    if not math.isfinite(cost) or cost < 0:
        raise ValueError("cost_r_must_be_a_non_negative_number")
    if not math.isfinite(win) or win <= 0 or not math.isfinite(loss) or loss <= 0:
        raise ValueError("win_and_loss_must_be_positive_R_multiples")
    return (loss + cost) / (win + loss)


def binomial_tail(hits: int, samples: int, probability: float) -> float:
    """P(X >= hits) for X ~ Binomial(samples, probability), one-sided, in logs.

    Exact rather than normal-approximated: the samples here are small enough that the
    approximation is the thing that would flatter the engine.
    """
    if samples <= 0:
        return 1.0
    if hits <= 0:
        return 1.0
    if hits > samples:
        return 0.0
    if probability <= 0.0:
        return 0.0
    if probability >= 1.0:
        return 1.0
    log_p, log_q = math.log(probability), math.log1p(-probability)
    log_n_factorial = math.lgamma(samples + 1)
    total = 0.0
    for successes in range(hits, samples + 1):
        log_term = (log_n_factorial - math.lgamma(successes + 1)
                    - math.lgamma(samples - successes + 1)
                    + successes * log_p + (samples - successes) * log_q)
        total += math.exp(log_term)
    return min(1.0, total)


def non_overlapping(rows: list[dict[str, Any]], interval_seconds: int,
                    horizon: int = HORIZON_CANDLES) -> list[dict[str, Any]]:
    """Keep only observations whose scoring window does not overlap the one before it.

    A three-bar forecast scored at every bar overlaps its neighbours, and overlapping
    observations make every p-value optimistic. The kept rows are the effective sample.
    """
    kept: list[dict[str, Any]] = []
    last_target = None
    for row in sorted(rows, key=lambda item: int(item["target_timestamp"])):
        target = int(row["target_timestamp"])
        origin = target - interval_seconds * horizon
        if last_target is not None and origin < last_target:
            continue
        kept.append(row)
        last_target = target
    return kept


def _direction(origin: float, final: float) -> int:
    if final > origin:
        return 1
    if final < origin:
        return -1
    return 0


def evaluate_rows(rows: list[dict[str, Any]], cost_r: float,
                  interval_seconds: int) -> dict[str, Any]:
    """Score already-resolved rows for one cell. No I/O, so a test can drive it directly."""
    effective = non_overlapping(rows, interval_seconds)
    hits = misses = 0
    for row in effective:
        origin = float(row["origin_close"])
        forecast = _direction(origin, float(row["forecast_close"]))
        actual = _direction(origin, float(row["actual_close"]))
        if forecast == 0 or actual == 0:
            continue
        if forecast == actual:
            hits += 1
        else:
            misses += 1
    samples = hits + misses
    break_even = break_even_hit_rate(cost_r)
    hit_rate = (hits / samples) if samples else None
    p_value = binomial_tail(hits, samples, break_even) if samples else None
    if samples < MIN_EFFECTIVE_OBSERVATIONS:
        state = INSUFFICIENT_EVIDENCE
    elif p_value is not None and p_value <= PER_CELL_ALPHA:
        state = ALLOWED
    else:
        state = STATISTICALLY_REJECTED
    return {
        "state": state,
        "allowed": state == ALLOWED,
        "raw_observations": len(rows),
        "effective_observations": samples,
        "hits": hits,
        "misses": misses,
        "hit_rate": round(hit_rate, 4) if hit_rate is not None else None,
        "break_even_hit_rate": round(break_even, 4),
        "cost_per_r": round(float(cost_r), 4),
        "p_value": round(p_value, 6) if p_value is not None else None,
        "alpha": round(PER_CELL_ALPHA, 6),
        "minimum_effective_observations": MIN_EFFECTIVE_OBSERVATIONS,
        "window_days": WINDOW_DAYS,
    }


def cost_per_r(instrument: str, timeframe: str) -> float | None:
    """The measured cost of one trade on this slot, in R, or None when it is unmeasured.

    None is not "cheap": an unmeasured slot blocks, because a gate that assumed a good
    spread would be inventing the number it is testing against.
    """
    import cost_probe
    try:
        profile = cost_probe.feed_slot_profile()
    except Exception:  # noqa: BLE001 - an unreadable cost store is an unmeasured slot
        return None
    slot = profile.get(f"{instrument.upper()}|{timeframe}")
    if not slot:
        return None
    value = slot.get("median_cost_per_r")
    if value is None or not math.isfinite(float(value)):
        return None
    return float(value)


def evaluate(engine_id: str, instrument: str, timeframe: str,
             now: int | None = None) -> dict[str, Any]:
    """The gate's answer for one engine, one instrument, one timeframe."""
    stamp = int(now if now is not None else time.time())
    cost = cost_per_r(instrument, timeframe)
    rows = forecast_monitor.resolved_engine_observations(
        engine_id, instrument, timeframe, horizon=HORIZON_CANDLES,
        since=stamp - WINDOW_DAYS * 86400)
    result = {
        "engine_id": str(engine_id),
        "instrument": str(instrument).upper(),
        "timeframe": str(timeframe),
        "checked_at": stamp,
        "cost_source": "feed_cost_measurement",
    }
    if cost is None:
        result.update({"state": NO_COST_MEASUREMENT, "allowed": False,
                       "reason": "cost_per_r_unmeasured_for_this_slot"})
        return result
    if not rows:
        result.update({"state": NO_OBSERVATIONS, "allowed": False,
                       "raw_observations": 0, "effective_observations": 0,
                       "cost_per_r": round(cost, 4),
                       "break_even_hit_rate": round(break_even_hit_rate(cost), 4),
                       "minimum_effective_observations": MIN_EFFECTIVE_OBSERVATIONS})
        return result
    from timeframe_catalog import TIMEFRAME_SECONDS
    result.update(evaluate_rows(rows, cost, TIMEFRAME_SECONDS[timeframe]))
    return result
