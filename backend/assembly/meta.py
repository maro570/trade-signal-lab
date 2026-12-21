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


def _decide(usable: list[dict[str, Any]],
            skill: dict[str, dict[str, Any]] | None) -> dict[str, Any]:
    """The weighted blend for one non-empty set of engines: the arithmetic, no policy."""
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
    dispersion = math.sqrt(sum((item["return_pct"] - expected) ** 2 * item["weight"]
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
        confidence = 1.0 if len(usable) == 1 else 0.5
    leader = max(contributions, key=lambda item: abs(item["contribution_pct"]))
    return {
        "direction": direction,
        "expected_return_pct": round(expected, 6),
        "confidence": confidence,
        "dispersion_pct": round(dispersion, 6),
        "reason": reason,
        "basis": weighted["basis"],
        "engines_used": engine_ids,
        "engines_measured": weighted["measured_engines"],
        "contributions": sorted(contributions, key=lambda item: -abs(item["contribution_pct"])),
        "largest_influence": leader["engine_id"],
    }


def combine(panel: dict[str, Any] | None,
            skill: dict[str, dict[str, Any]] | None = None,
            gate: dict[str, Any] | None = None,
            enforce: bool = False) -> dict[str, Any]:
    """The meta engine: one expected move, one direction, and who moved it.

    `gate` is a `skill_gate.evaluate` result: the per-engine answer to "is this engine better
    than a forecast that never moves". When it is given it is recorded beside the decision.
    When `enforce` is also true it decides whether the engines are allowed to speak at all: an
    engine that has not beaten the baseline is dropped by name, and a panel where no engine has
    beaten it returns WAIT with that reason instead of a direction.

    Shadow is the default on purpose. The demo run exists to produce resolved forecasts, and a
    merge that refuses to speak produces none of them; the shadow record is what collects the
    evidence that would justify enforcing the gate later.
    """
    results = (panel or {}).get("results") or []
    usable = [row for row in results if _usable(row)]
    dropped = [
        {"engine_id": row.get("engine_id"),
         "status": row.get("status"),
         "reason": row.get("detail") or "; ".join(row.get("missing") or []) or row.get("status")}
        for row in results if not _usable(row)
    ]
    gate = gate if isinstance(gate, dict) and gate else None
    beating = [str(item) for item in (gate or {}).get("beating") or []]
    enforced = bool(enforce and gate is not None)
    if enforced and beating:
        kept = []
        for row in usable:
            if str(row["engine_id"]) in beating:
                kept.append(row)
            else:
                dropped.append({"engine_id": row.get("engine_id"),
                                "status": "no_measurable_skill",
                                "reason": "skill_gate:engine_does_not_beat_driftless_baseline"})
        usable = kept
    if not usable:
        reason = "no_engine_could_run" if results else "no_engine_was_asked"
        if enforced and gate is not None:
            reason = "no_engine_beats_driftless_baseline"
        out = {
            "available": False,
            "direction": "WAIT",
            "expected_return_pct": None,
            "confidence": 0.0,
            "reason": reason,
            "engines_used": [],
            "dropped": dropped,
            "contributions": [],
            "basis": "none",
            "caveat": CAVEAT,
            "execution": "research_only_no_orders_sent",
        }
        if gate is not None:
            out["skill_gate"] = _gate_record(gate, enforced, beating, None)
        return out
    decided = _decide(usable, skill)
    if enforced and not beating:
        decided["direction"] = "WAIT"
        decided["reason"] = "no_engine_beats_driftless_baseline"
    decided.update({
        "available": True,
        "dropped": dropped,
        "deadband_pct": MIN_EXPECTED_MOVE_PCT,
        "caveat": CAVEAT,
        "execution": "research_only_no_orders_sent",
    })
    if gate is not None:
        beating_rows = [row for row in usable if str(row["engine_id"]) in beating]
        shadow = _decide(beating_rows, skill) if beating_rows else None
        decided["skill_gate"] = _gate_record(gate, enforced, beating, shadow)
    return decided


def _gate_record(gate: dict[str, Any], enforced: bool, beating: list[str],
                 shadow: dict[str, Any] | None) -> dict[str, Any]:
    """What the gate said, what it was allowed to do, and what it would say if it were."""
    return {
        "verdict": gate.get("verdict"),
        "baseline": gate.get("baseline"),
        "enforced": enforced,
        "engines": gate.get("engines") or {},
        "beating": beating,
        "measured": gate.get("measured") or [],
        "unmeasured": gate.get("unmeasured") or [],
        "thresholds": gate.get("thresholds") or {},
        "samples_used": gate.get("samples_used"),
        "would_be_direction": (shadow or {}).get("direction", "WAIT"),
    }
