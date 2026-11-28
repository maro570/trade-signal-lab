import pytest

from TSL_HISTORICAL_ENGINE_OPTIMIZER import (
    ENGINE_PEAK_RSS_MB,
    MEMORY_SAFETY_MARGIN_MB,
    required_engine_headroom_mb,
)


def test_each_approved_engine_has_a_measured_peak_plus_margin():
    assert set(ENGINE_PEAK_RSS_MB) == {
        "chronos_bolt_tiny", "chronos_2", "granite_ttm_r2", "kronos_mini",
        "toto_2_22m", "toto_2_4m", "tirex", "sundial_base_128m",
    }
    for engine, peak in ENGINE_PEAK_RSS_MB.items():
        assert required_engine_headroom_mb(engine) == peak + MEMORY_SAFETY_MARGIN_MB


def test_unknown_engine_fails_closed_without_a_memory_profile():
    with pytest.raises(RuntimeError, match="No measured memory profile"):
        required_engine_headroom_mb("unapproved_engine")


def test_memory_margin_cannot_be_configured_below_128_mb():
    assert MEMORY_SAFETY_MARGIN_MB >= 128
