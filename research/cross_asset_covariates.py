"""The cross-asset covariate experiment: the parts that can be checked without a model.

docs/CROSS_ASSET_COVARIATES_PREREGISTRATION.md fixes what is being tested. This module is the
machinery around it, and it is deliberately separate from the engine call: aligning the series,
cutting the windows, scoring one arm, comparing two arms, and applying the decision rule. Every
one of those can be wrong in a way that flatters the result, so each is a small function with
its own test.

What it cannot do: run chronos-3-mini. The engine call happens on the server, in the model's own
virtualenv, and this module only consumes the forecasts it produces. A forecast that is missing
for an evaluation bar is missing for both arms, so the comparison stays paired instead of
quietly scoring each arm on whichever bars it happened to answer.
"""
from __future__ import annotations

import math
from typing import Any, Iterable, Sequence

STEP_BARS = 3
MAX_EVALUATION_BARS = 300
SPLITS = (("search", 0.40), ("confirm", 0.30), ("validate", 0.30))
MIN_SKILL = 0.0
MIN_T_STAT = 2.0


def align(series: dict[str, Sequence[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    """Keep only the timestamps every series has, and return them in time order.

    A covariate that is missing an hour would otherwise shift every later bar by one, which
    reads as a model that learned nothing rather than as data that was never aligned. The
    intersection is the honest panel: same bars for both arms, same bars for every covariate.
    """
    if not series:
        return {}
    common: set[int] | None = None
    for rows in series.values():
        stamps = {int(row["timestamp"]) for row in rows}
        common = stamps if common is None else (common & stamps)
    if not common:
        return {name: [] for name in series}
    ordered = sorted(common)
    index = {stamp: position for position, stamp in enumerate(ordered)}
    aligned: dict[str, list[dict[str, Any]]] = {}
    for name, rows in series.items():
        by_stamp = {int(row["timestamp"]): row for row in rows}
        aligned[name] = [by_stamp[stamp] for stamp in ordered if stamp in index]
    return aligned


def split_windows(count: int) -> dict[str, tuple[int, int]]:
    """Contiguous search / confirm / validate ranges over the aligned window.

    The fractions are the ones in the pre-registration and are not parameters to tune. A window
    that is too short to give every split at least a few bars returns empty ranges rather than
    a short split that would be reported as if it were the same test.
    """
    if count <= 0:
        return {name: (0, 0) for name, _ in SPLITS}
    bounds: dict[str, tuple[int, int]] = {}
    start = 0
    for position, (name, fraction) in enumerate(SPLITS):
        end = count if position == len(SPLITS) - 1 else start + int(round(count * fraction))
        bounds[name] = (start, max(start, min(end, count)))
        start = bounds[name][1]
    if any(end - begin < 10 for begin, end in bounds.values()):
        return {name: (0, 0) for name, _ in SPLITS}
    return bounds


def evaluation_indices(start: int, end: int, *, step: int = STEP_BARS,
                       cap: int = MAX_EVALUATION_BARS) -> list[int]:
    """The bars to forecast at, evenly spread and never overlapping.

    Non-overlapping matters: a three-bar horizon sampled every bar produces three near-copies of
    the same forecast, and a t-statistic computed over them pretends to three times the evidence
    there is. The cap is applied by thinning the step, never by taking a prefix, so a longer
    window cannot be read as a stronger result.
    """
    span = end - start
    if span <= 0:
        return []
    stride = max(int(step), 1)
    available = len(range(start, end, stride))
    if available > cap:
        stride = max(stride, int(math.ceil(span / float(cap))))
    return list(range(start, end, stride))


def score(pairs: Sequence[tuple[float, float]]) -> dict[str, Any]:
    """One arm's error, the driftless baseline's error, and the skill between them."""
    clean = [(float(predicted), float(realized)) for predicted, realized in pairs
             if math.isfinite(float(predicted)) and math.isfinite(float(realized))]
    if not clean:
        return {"samples": 0, "mae": None, "baseline_mae": None, "skill": None,
                "direction_accuracy": None}
    errors = [abs(predicted - realized) for predicted, realized in clean]
    baseline_errors = [abs(realized) for _, realized in clean]
    mae = sum(errors) / len(errors)
    baseline_mae = sum(baseline_errors) / len(baseline_errors)
    hits = sum(1 for predicted, realized in clean if (predicted > 0) == (realized > 0))
    return {
        "samples": len(clean),
        "mae": round(mae, 8),
        "baseline_mae": round(baseline_mae, 8),
        "skill": None if baseline_mae <= 0 else round(1.0 - mae / baseline_mae, 6),
        "direction_accuracy": round(hits / len(clean), 4),
    }


def compare(a_pairs: Sequence[tuple[float, float]],
            b_pairs: Sequence[tuple[float, float]]) -> dict[str, Any]:
    """Paired comparison of two arms on the same bars: is B closer than A, and by enough?

    The statistic is the paired difference in absolute error, B minus A, so a negative mean
    means B is closer. Bars present in only one arm are dropped from both: an unpaired
    comparison would let an arm that answered the easy bars win.
    """
    if len(a_pairs) != len(b_pairs):
        raise ValueError("arms_must_be_paired_on_the_same_bars")
    differences = []
    for (predicted_a, realized_a), (predicted_b, realized_b) in zip(a_pairs, b_pairs):
        error_a = abs(float(predicted_a) - float(realized_a))
        error_b = abs(float(predicted_b) - float(realized_b))
        if math.isfinite(error_a) and math.isfinite(error_b):
            differences.append(error_b - error_a)
    if len(differences) < 2:
        return {"samples": len(differences), "mean_difference": None, "t_stat": None,
                "better_arm": None}
    mean = sum(differences) / len(differences)
    variance = sum((value - mean) ** 2 for value in differences) / (len(differences) - 1)
    t_stat = None if variance <= 0 else mean / math.sqrt(variance / len(differences))
    return {
        "samples": len(differences),
        "mean_difference": round(mean, 8),
        "t_stat": None if t_stat is None else round(t_stat, 3),
        "better_arm": "B" if mean < 0 else "A",
    }


def verdict(targets: dict[str, dict[str, dict[str, Any]]]) -> dict[str, Any]:
    """Apply the pre-registered rule to the per-target, per-window results.

    `targets` is {symbol: {window_name: {"a": score, "b": score, "compare": compare}}}. The rule
    is fixed in the pre-registration: B must be closer than A with a t of at least 2 and a
    positive skill in confirm and validate, on every declared target. One miss closes the line.
    """
    checks: list[dict[str, Any]] = []
    for symbol in sorted(targets):
        for window in ("confirm", "validate"):
            row = (targets[symbol] or {}).get(window) or {}
            score_b = row.get("b") or {}
            score_a = row.get("a") or {}
            comparison = row.get("compare") or {}
            skill_b = score_b.get("skill")
            skill_a = score_a.get("skill")
            t_stat = comparison.get("t_stat")
            closer = (skill_b is not None and skill_a is not None and skill_b > skill_a)
            significant = t_stat is not None and t_stat <= -MIN_T_STAT
            positive = skill_b is not None and skill_b > MIN_SKILL
            checks.append({
                "target": symbol,
                "window": window,
                "b_closer_than_a": closer,
                "significant": significant,
                "b_beats_baseline": positive,
                "skill_a": skill_a,
                "skill_b": skill_b,
                "t_stat": t_stat,
            })
    passed = bool(checks) and all(row["b_closer_than_a"] and row["significant"]
                                  and row["b_beats_baseline"] for row in checks)
    return {
        "adopt_cross_asset": passed,
        "verdict": "cross_asset_covariates_help" if passed else "cross_asset_covariates_do_not_help",
        "checks": checks,
        "rule": ("B must be closer than A with a paired t of at least 2.0 and a positive skill "
                 "in confirm and validate, on every declared target"),
        "execution": "research_only_no_orders_sent",
    }
