"""One engine out of nine: every forecast in, one number and one decision out.

The honest caveat, stated here rather than only in a chat: this is a better-built version of
something that has already failed once. The eight-engine ensemble built on 2026-12-16 was
measured against assuming no change and lost - every engine individually, the ensemble itself,
and the fusion of engines with strategies (README, docs/SLOW_TREND_DAILY_RESULT.md,
docs/SWEEP_CONTINUATION_RESULT.md). Nothing about combining forecasts better makes the inputs
informative. What this does add is the thing that was missing then: the per-engine record is
kept underneath the combined number, so when the combined number is wrong the journal says
which engine dragged it, instead of the whole thing being a single opaque average.

How the combination works:

* Weight by measured skill where it exists. Skill is the engine's mean absolute error on the
  forecasts this deployment has already resolved against the next close, taken from the
  journal. An engine with fewer than `MIN_SKILL_SAMPLES` resolved forecasts has not been
  measured and is not weighted by a number it does not have.
* Equal weight where it does not. An unmeasured engine gets the average weight of the measured
  ones, not zero: dropping it would mean the combined number silently depends on which engines
  happen to have history.
* Drop what cannot run. An engine that is unavailable, failed, or returned nothing usable is
  left out of the arithmetic and named in `dropped`, with its reason. One engine loaded gives a
  valid answer; nine give a weighted one.
* Refuse a coin toss. When the weighted mean sits inside the weighted dispersion, the direction
  is WAIT and the reason says so. A blend that disagrees with itself is not a signal.
"""
from __future__ import annotations

import math
from typing import Any

MIN_SKILL_SAMPLES = 5
#: Below this absolute weighted expected move the direction is noise, not a call. It is a
#: deadband in percent of price, and it is stated rather than searched.
MIN_EXPECTED_MOVE_PCT = 0.01

CAVEAT = (
    "الدمج ده نسخة أحسن من حاجة اتجربت قبل كده وخسرت: مجموعة التمانية محركات في ديسمبر "
    "خسرت قدام إنك متعملش حاجة. اللي اتحسن هنا إن كل محرك بيتسجل لوحده، فلو الرقم "
    "النهائي غلط تعرف مين جرّه."
)


def _usable(result: dict[str, Any]) -> bool:
    return (result.get("status") == "running"
            and isinstance(result.get("return_pct"), (int, float))
            and math.isfinite(float(result["return_pct"])))


def weights_for(engine_ids: list[str], skill: dict[str, dict[str, Any]] | None) -> dict[str, Any]:
    """Weights for the engines that can run, from measured skill where it exists.

    Inverse mean absolute error is the weight: an engine that is wrong by half as much counts
    twice as much. Everything is normalised, so the numbers are shares of one combined forecast
    rather than absolute scores.
    """
    skill = skill or {}
    measured: dict[str, float] = {}
    for engine_id in engine_ids:
        row = skill.get(engine_id) or {}
        samples = int(row.get("samples") or 0)
        mae = row.get("mae")
        if samples >= MIN_SKILL_SAMPLES and isinstance(mae, (int, float)) and mae > 0:
            measured[engine_id] = 1.0 / float(mae)
    if measured:
        average = sum(measured.values()) / len(measured)
        raw = {engine_id: measured.get(engine_id, average) for engine_id in engine_ids}
        basis = "measured_skill"
    else:
        raw = {engine_id: 1.0 for engine_id in engine_ids}
        basis = "equal_weight"
    total = sum(raw.values()) or 1.0
    return {
        "basis": basis,
        "weights": {engine_id: round(value / total, 6) for engine_id, value in raw.items()},
        "measured_engines": sorted(measured),
        "minimum_samples": MIN_SKILL_SAMPLES,
    }


def decide(contributions: list[dict[str, Any]]) -> dict[str, Any]:
    """The decision rule, applied to any set of weighted contributions.

    Factored out so the combined number and the leave-one-out question are answered by the same
    rule: if the two ever diverged, "would it have changed the call" would be measuring a
    different decision from the one that was actually taken.
    """
    total_weight = sum(float(item["weight"]) for item in contributions) or 1.0
    expected = sum(float(item["weight"]) * float(item["return_pct"])
                   for item in contributions) / total_weight
    dispersion = math.sqrt(sum((float(item["return_pct"]) - expected) ** 2
                               * (float(item["weight"]) / total_weight)
                               for item in contributions))
    if abs(expected) < MIN_EXPECTED_MOVE_PCT:
        direction, reason = "WAIT", "expected_move_inside_deadband"
    elif abs(expected) < dispersion:
        direction, reason = "WAIT", "blend_disagrees_with_itself"
    else:
        direction = "BUY" if expected > 0 else "SELL"
        reason = "weighted_consensus"
    confidence = 0.0
    if dispersion > 0:
        confidence = round(min(1.0, abs(expected) / (abs(expected) + dispersion)), 4)
    elif expected:
        confidence = 1.0 if len(contributions) == 1 else 0.5
    return {"direction": direction, "expected_return_pct": round(expected, 6),
            "dispersion_pct": round(dispersion, 6), "confidence": confidence, "reason": reason}


def without(meta: dict[str, Any] | None, engine_id: str) -> dict[str, Any] | None:
    """What the combined number would have been if one engine had not been in it.

    "The engine whose absence would have changed the call" is a claim that can be defended;
    "the largest contribution" is not, because a large contribution in the same direction as
    the rest changes nothing about the answer. The remaining weights are renormalised, exactly
    as they would have been had the engine never run.
    """
    contributions = list((meta or {}).get("contributions") or [])
    if len(contributions) < 2:
        return None
    reduced = [item for item in contributions if str(item.get("engine_id")) != str(engine_id)]
    if len(reduced) == len(contributions):
        return None
    outcome = decide(reduced)
    actual = str((meta or {}).get("direction"))
    return {"engine_id": engine_id,
            "direction": outcome["direction"],
            "expected_return_pct": outcome["expected_return_pct"],
            "dispersion_pct": outcome["dispersion_pct"],
            "reason": outcome["reason"],
            "would_change_call": outcome["direction"] != actual,
            "actual_direction": actual}


def attribution(meta: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Leave-one-out for every engine in the decision, the ones that would change it first."""
    rows = []
    for item in (meta or {}).get("contributions") or []:
        result = without(meta, str(item.get("engine_id")))
        if result is not None:
            rows.append(result)
    rows.sort(key=lambda row: (not row["would_change_call"],
                               -abs(row["expected_return_pct"]
                                    - float((meta or {}).get("expected_return_pct") or 0.0))))
    return rows


def combine(panel: dict[str, Any] | None,
            skill: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """The meta engine: one expected move, one direction, and who moved it."""
    results = (panel or {}).get("results") or []
    usable = [row for row in results if _usable(row)]
    dropped = [
        {"engine_id": row.get("engine_id"),
         "status": row.get("status"),
         "reason": row.get("detail") or "; ".join(row.get("missing") or []) or row.get("status")}
        for row in results if not _usable(row)
    ]
    if not usable:
        return {
            "available": False,
            "direction": "WAIT",
            "expected_return_pct": None,
            "confidence": 0.0,
            "reason": "no_engine_could_run" if results else "no_engine_was_asked",
            "engines_used": [],
            "dropped": dropped,
            "contributions": [],
            "basis": "none",
            "caveat": CAVEAT,
            "execution": "research_only_no_orders_sent",
        }
    engine_ids = [str(row["engine_id"]) for row in usable]
    weighted = weights_for(engine_ids, skill)
    weights = weighted["weights"]
    contributions = []
    expected = 0.0
    for row in usable:
        engine_id = str(row["engine_id"])
        share = weights[engine_id]
        move = float(row["return_pct"])
        expected += share * move
        contributions.append({"engine_id": engine_id, "weight": share,
                              "return_pct": round(move, 6),
                              "contribution_pct": round(share * move, 6)})
    decision = decide(contributions)
    expected, dispersion = decision["expected_return_pct"], decision["dispersion_pct"]
    direction, reason = decision["direction"], decision["reason"]
    confidence = decision["confidence"]
    leader = max(contributions, key=lambda item: abs(item["contribution_pct"]))
    return {
        "available": True,
        "direction": direction,
        "expected_return_pct": round(expected, 6),
        "confidence": confidence,
        "dispersion_pct": round(dispersion, 6),
        "reason": reason,
        "basis": weighted["basis"],
        "engines_used": engine_ids,
        "engines_measured": weighted["measured_engines"],
        "dropped": dropped,
        "contributions": sorted(contributions, key=lambda item: -abs(item["contribution_pct"])),
        "largest_influence": leader["engine_id"],
        "deadband_pct": MIN_EXPECTED_MOVE_PCT,
        "caveat": CAVEAT,
        "execution": "research_only_no_orders_sent",
    }
