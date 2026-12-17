"""Which of the approved engines this container can actually run, and why.

The catalogue in eight_engine_runtime lists eight approved engines. This module says how
many of them fit, so the ensemble gate, the config store, the config API and decision
fusion all read one answer instead of each carrying its own copy of the invariant.

Measured on 2026-12-17 in the deployed container, each engine run alone through
run_engine_forecast with the API idle and the container sampled every half second:

    kronos_mini 607 MB, toto_2_4m 836, chronos_bolt_tiny 811, granite_ttm_r2 911,
    toto_2_22m 991, tirex 1035 measured (930 recorded - unsettled), flowstate_r1 1036,
    chronos_2 1242

The container is 1561 MB and the guard refuses a pass unless 450 MB stays free beside the
API, which leaves about 960 MB for the pass. The four cheapest keep their worst single
peak at 911 MB and leave about 500 MB free. Each of the four left out breaks that alone.

This is a capacity decision, not a claim that the reduced set forecasts better: the
research has found no demonstrated edge for the ensemble either way, and a pass that
cannot run produces no candidate at all.
"""
from __future__ import annotations

CONTAINER_MB = 1561
API_RESIDENT_MB = 150
CAPACITY_ENGINE_IDS = ("kronos_mini", "toto_2_4m", "chronos_bolt_tiny", "granite_ttm_r2")


def capacity_subset(engine_ids) -> tuple[str, ...]:
    """Reduce a stored engine list to the set this container can actually run.

    Intersection, never translation: a stored row can name engines that are approved but
    too heavy to run here, and it can name engines that no longer exist. Keeping only what
    is in CAPACITY_ENGINE_IDS means nothing unknown can enter through a stale row, and an
    empty intersection falls back to the whole capacity set rather than refusing the row -
    a deployment that is running right now should not stop because its settings predate
    this decision.
    """
    kept = tuple(engine_id for engine_id in engine_ids if engine_id in CAPACITY_ENGINE_IDS)
    return kept or CAPACITY_ENGINE_IDS
