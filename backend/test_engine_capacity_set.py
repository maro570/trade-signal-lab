"""The ensemble must fit the container it runs in, not the other way round.

How the rest of the suite should assert this, so a capacity change costs one pass and not
ten: assert the property, not the number. "Every engine in the capacity set is required",
"a stored row can only narrow and never widen", and "the kept set's worst peak plus the
app plus the guard fits the container" are invariants that survive the next change. "There
are eight" and "there are four" are just today's values of one of them, and each of those
literals fails again the moment an engine is added or comes back. The arithmetic check
below is the one place a number is allowed to be asserted, so a change in the set still
has to be argued for somewhere.
"""
import os

import eight_engine_runtime as runtime
import engine_config_store

CONTAINER_MB = 1561          # measured cgroup limit of the deployed container
API_RESIDENT_MB = 150        # uvicorn with the app loaded, measured at ~118 MB RSS
# Where the container-dip measurement came out above the runtime's own recorded peak,
# the higher number is what the set is planned against. tirex is the one that matters:
# it is recorded at 930 MB, which would leave 481 MB and fit, but measured 1,035 MB on
# 2026-12-17, which leaves 376 MB and does not. Until its worker reports a peak that
# settles it, it is planned against the higher figure.
MEASURED_PEAK_MB = {"tirex": 1035}


def planning_peak(engine_id: str) -> int:
    return max(runtime.ENGINE_PEAK_RSS_MB[engine_id], MEASURED_PEAK_MB.get(engine_id, 0))


def guard_mb() -> int:
    return int(os.getenv("TSL_ENGINE_MIN_HEADROOM_MB", "450"))


def free_after(engine_id: str) -> int:
    return CONTAINER_MB - planning_peak(engine_id) - API_RESIDENT_MB


def test_the_runnable_set_fits_beside_the_api_and_the_guard():
    worst = max(planning_peak(e) for e in runtime.CAPACITY_ENGINE_IDS)
    assert CONTAINER_MB - worst - API_RESIDENT_MB >= guard_mb(), (
        f"worst kept engine peaks at {worst} MB, which leaves "
        f"{CONTAINER_MB - worst - API_RESIDENT_MB} MB, under the {guard_mb()} MB guard")


def test_every_engine_left_out_breaks_the_rule_on_its_own():
    dropped = [e for e in runtime.ENGINE_IDS if e not in runtime.CAPACITY_ENGINE_IDS]
    assert dropped, "nothing was dropped, so this test is not testing the decision"
    for engine_id in dropped:
        assert free_after(engine_id) < guard_mb(), (
            f"{engine_id} leaves {free_after(engine_id)} MB, so it could have been kept")


def test_the_set_is_the_cheapest_engines_that_fit():
    dropped = {e for e in runtime.ENGINE_IDS if e not in runtime.CAPACITY_ENGINE_IDS}
    kept_worst = max(planning_peak(e) for e in runtime.CAPACITY_ENGINE_IDS)
    for engine_id in dropped:
        assert planning_peak(engine_id) >= kept_worst, (
            f"{engine_id} is cheaper than a kept engine and was dropped anyway")


def test_execution_order_runs_only_the_capacity_set_heaviest_first():
    order = runtime.ensemble_execution_order()
    assert set(order) == set(runtime.CAPACITY_ENGINE_IDS)
    peaks = [runtime.ENGINE_PEAK_RSS_MB[e] for e in order]
    assert peaks == sorted(peaks, reverse=True)


def test_default_config_asks_for_exactly_the_engines_that_can_run():
    defaults = engine_config_store._defaults()
    assert defaults["global"]["minimum_active_engines"] == len(runtime.CAPACITY_ENGINE_IDS)
