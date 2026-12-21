"""Does any engine beat doing nothing? One table, per engine, from resolved forecasts.

`meta.combine` always produces a number: it weights the forecasts, averages them, and compares
the average with its own dispersion. That arithmetic cannot return "these engines are not better
than standing still", and standing still is the only benchmark that has ever mattered here -
every engine in this project, and the eight-engine ensemble of them, already measured worse than
a forecast that never moves (README, docs/SLOW_TREND_DAILY_RESULT.md,
docs/SWEEP_CONTINUATION_RESULT.md).

This module asks the missing question for each engine, using only forecasts that have been
resolved against the close that arrived:

    error           mean(|forecast return - realized return|)
    baseline_error  mean(|0 - realized return|)      <- the driftless forecast
    skill           1 - error / baseline_error

Skill above zero means the engine was less wrong than doing nothing; below zero means it was
worse. A positive skill is not enough on its own, because twenty samples of luck produce one, so
the per-observation edge (baseline error minus engine error) is also tested with a paired
t-statistic. An engine counts as beating the baseline only when the sample count, the skill
score and the t-statistic all clear their thresholds, and the thresholds are stated here rather
than tuned: 20 resolved forecasts, 5% skill, t of 2.

Nothing here places an order or picks a direction. It answers one question with a name and a
number per engine, so that a decision can carry the answer beside it instead of a number that
looks equally trustworthy whichever engines produced it.
"""
from __future__ import annotations

import math
import os
from typing import Any

MIN_SAMPLES = 20
MIN_SKILL = 0.05
MIN_T_STAT = 2.0
BASELINE = "driftless_zero_return_pct"
ENFORCE_ENV = "TSL_SKILL_GATE_ENFORCE"


def enforce_requested(environ: Any = None) -> bool:
    """Whether the gate may change a live direction instead of only recording what it would say.

    Off by default on purpose. A demo run that never trades measures nothing, and the shadow
    record is what produces the evidence that would justify turning this on.
    """
    source = environ if environ is not None else os.environ
    return str(source.get(ENFORCE_ENV, "")).strip().lower() in {"1", "true", "yes", "on"}


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _t_stat(differences: list[float]) -> tuple[float | None, bool]:
    """Paired t on the per-observation edge, with the degenerate case named.

    Zero dispersion with a positive mean is a real edge - the engine was better every single
    time - but it makes the t-statistic infinite, and an infinite number in a JSON payload is a
    bug waiting to happen. The caller treats `zero_dispersion` as decisive instead.
    """
    count = len(differences)
    if count < 2:
        return None, False
    mean = sum(differences) / count
    variance = sum((value - mean) ** 2 for value in differences) / (count - 1)
    if variance <= 0:
        return None, True
    return mean / math.sqrt(variance / count), False


def evaluate(rows: Any, *, min_samples: int = MIN_SAMPLES, min_skill: float = MIN_SKILL,
             min_t_stat: float = MIN_T_STAT) -> dict[str, Any]:
    """The per-engine table, and the one-line verdict the merged engine can carry.

    `rows` are resolved forecasts: dicts with `engine_id`, `predicted_return_pct` and
    `realized_return_pct`. A row that is missing a number is counted in `ignored_rows` rather
    than turned into a zero - an unscored forecast is not evidence of skill.
    """
    grouped: dict[str, list[tuple[float, float]]] = {}
    ignored = 0
    for row in rows or []:
        try:
            engine_id = str(row.get("engine_id") or "")
            predicted = _finite(row.get("predicted_return_pct"))
            realized = _finite(row.get("realized_return_pct"))
        except AttributeError:
            ignored += 1
            continue
        if not engine_id or predicted is None or realized is None:
            ignored += 1
            continue
        grouped.setdefault(engine_id, []).append((predicted, realized))

    engines: dict[str, dict[str, Any]] = {}
    for engine_id in sorted(grouped):
        pairs = grouped[engine_id]
        errors = [abs(predicted - realized) for predicted, realized in pairs]
        baseline_errors = [abs(realized) for _, realized in pairs]
        samples = len(pairs)
        mae = sum(errors) / samples
        baseline_mae = sum(baseline_errors) / samples
        skill = None if baseline_mae <= 0 else 1.0 - mae / baseline_mae
        differences = [baseline - error for baseline, error in zip(baseline_errors, errors)]
        mean_edge = sum(differences) / samples
        t_stat, zero_dispersion = _t_stat(differences)
        if samples < min_samples:
            verdict = "unmeasured"
        elif skill is None or skill < min_skill:
            verdict = "no_better_than_baseline"
        elif zero_dispersion and mean_edge > 0:
            verdict = "beats_baseline"
        elif t_stat is None or t_stat < min_t_stat:
            verdict = "no_better_than_baseline"
        else:
            verdict = "beats_baseline"
        engines[engine_id] = {
            "engine_id": engine_id,
            "samples": samples,
            "mae": round(mae, 6),
            "baseline_mae": round(baseline_mae, 6),
            "skill": None if skill is None else round(skill, 4),
            "mean_edge": round(mean_edge, 6),
            "t_stat": None if t_stat is None else round(t_stat, 3),
            "zero_dispersion": zero_dispersion,
            "verdict": verdict,
        }

    beating = [engine_id for engine_id, row in engines.items()
               if row["verdict"] == "beats_baseline"]
    return {
        "baseline": BASELINE,
        "verdict": "engine_skill_established" if beating else "no_engine_beats_baseline",
        "beating": beating,
        "measured": [engine_id for engine_id, row in engines.items()
                     if row["verdict"] != "unmeasured"],
        "unmeasured": [engine_id for engine_id, row in engines.items()
                       if row["verdict"] == "unmeasured"],
        "engines": engines,
        "samples_used": sum(row["samples"] for row in engines.values()),
        "ignored_rows": ignored,
        "thresholds": {"min_samples": min_samples, "min_skill": min_skill,
                       "min_t_stat": min_t_stat},
        "reading": ("skill above zero means the engine was less wrong than a forecast that never "
                    "moves; an engine is only counted once it also clears the sample and "
                    "t-statistic thresholds"),
        "execution": "research_only_no_orders_sent",
    }
