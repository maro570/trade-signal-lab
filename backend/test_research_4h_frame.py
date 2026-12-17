"""The 4h research frame: aggregated from 1h bars, research-only, never a product frame."""
import pytest

import candle_resample
import eight_engine_worker
import timeframe_catalog as tc

ALIGNED = 1797000000 - 1797000000 % 14400


def _hourly(count=8, base=1.1, volume=100.0, spread=0.00006):
    bars = []
    for i in range(count):
        bars.append({
            "timestamp": ALIGNED + i * 3600,
            "open": base + i * 0.001,
            "high": base + i * 0.001 + 0.002,
            "low": base + i * 0.001 - 0.001,
            "close": base + i * 0.001 + 0.0005,
            "volume": volume + i,
            "spread": spread + i * 0.000001,
        })
    return bars


def test_product_frames_are_untouched():
    assert tc.TIMEFRAMES == ("1m", "5m", "15m", "1h")
    assert tc.TIMEFRAME_SECONDS == {"1m": 60, "5m": 300, "15m": 900, "1h": 3600}


def test_four_hour_is_research_only_and_still_refused_by_the_scan():
    assert "4h" in tc.RESEARCH_TIMEFRAMES
    assert "4h" not in tc.TIMEFRAMES
    with pytest.raises(ValueError, match="scan_timeframe_unsupported:4h"):
        tc.scan_timeframes("5m,4h")


def test_flowstate_scale_factor_is_derived_from_bars_per_day():
    assert tc.flowstate_scale_factor("1m") == 24.0 / 1440
    assert tc.flowstate_scale_factor("5m") == 24.0 / 288
    assert tc.flowstate_scale_factor("15m") == 24.0 / 96
    assert tc.flowstate_scale_factor("1h") == 24.0 / 24
    assert tc.flowstate_scale_factor("4h") == 24.0 / 6
    for frame in tc.RESEARCH_TIMEFRAMES:
        expected = 24.0 / (86400.0 / tc.RESEARCH_TIMEFRAME_SECONDS[frame])
        assert tc.flowstate_scale_factor(frame) == pytest.approx(expected)


def test_worker_accepts_the_research_frame_and_still_refuses_unknown_ones():
    assert eight_engine_worker.supported_timeframe("4h") is True
    assert eight_engine_worker.supported_timeframe("1h") is True
    assert eight_engine_worker.supported_timeframe("2h") is False
    assert eight_engine_worker.supported_timeframe("30m") is False


def test_resample_aggregates_ohlc_volume_and_both_spread_measures():
    source = _hourly(count=8)
    bars, stats = candle_resample.resample_candles(source, "4h")
    assert len(bars) == 2
    assert stats["dropped_incomplete_buckets"] == 0
    assert stats["source_frame"] == "1h"
    first, first_source = bars[0], source[:4]
    assert first["open"] == first_source[0]["open"]
    assert first["high"] == max(b["high"] for b in first_source)
    assert first["low"] == min(b["low"] for b in first_source)
    assert first["close"] == first_source[-1]["close"]
    assert first["volume"] == pytest.approx(sum(b["volume"] for b in first_source))
    assert first["spread"] == first_source[-1]["spread"]
    assert first["spread_mean"] == pytest.approx(
        sum(b["spread"] for b in first_source) / 4)
    assert first["timestamp"] % 14400 == 0
    stamps = [b["timestamp"] for b in bars]
    assert all(b > a for a, b in zip(stamps, stamps[1:]))


def test_resample_drops_incomplete_buckets():
    source = _hourly(count=8)
    del source[6]
    bars, stats = candle_resample.resample_candles(source, "4h")
    assert len(bars) == 1
    assert stats["dropped_incomplete_buckets"] == 1


def test_resample_refuses_a_frame_with_no_rule():
    with pytest.raises(ValueError, match="no_resample_rule_for_frame:2h"):
        candle_resample.resample_candles(_hourly(count=4), "2h")


def test_resampled_bars_satisfy_the_rules_the_worker_enforces():
    bars, _ = candle_resample.resample_candles(_hourly(count=2048), "4h")
    assert len(bars) == 512
    stamps = [b["timestamp"] for b in bars]
    assert all(b > a for a, b in zip(stamps, stamps[1:]))
    for bar in bars:
        assert bar["high"] >= max(bar["open"], bar["close"], bar["low"])
        assert bar["low"] <= min(bar["open"], bar["close"], bar["high"])
        assert min(bar["open"], bar["high"], bar["low"], bar["close"]) > 0


def _candles(count=512):
    from types import SimpleNamespace
    out = []
    for i in range(count):
        base = 1.1 + i * 0.0001
        out.append(SimpleNamespace(timestamp=ALIGNED + i * 14400, open=base, high=base + 0.002,
                                   low=base - 0.001, close=base + 0.0005, volume=100.0))
    return out


@pytest.mark.parametrize("module_name,function_name,args", [
    ("ttm_research", "run_ttm_forecast", ()),
    ("chronos2_research", "run_chronos2_forecast", ()),
    ("foundation_models_research", "run_foundation_forecast", ("toto",)),
])
def test_research_engines_accept_the_4h_frame(module_name, function_name, args):
    """The worker gate is not the only one: each research engine validates the frame too.

    The call is allowed to fail later - the models are not loaded in this environment -
    but it must not fail on the frame, which is what a replay would hit on its first
    inference.
    """
    import importlib

    module = importlib.import_module(module_name)
    candles = _candles()
    try:
        getattr(module, function_name)(*args, candles, "4h", 3)
    except Exception as exc:  # noqa: BLE001 - the point is which error it is
        assert "Unsupported timeframe" not in str(exc), str(exc)
