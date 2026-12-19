"""The calibration gate blocks unless an engine clears its own cost, by more than chance.

The bar is pre-registered in docs/CALIBRATION_GATE.md. These tests pin the arithmetic and
the three states, and they fail if a future change quietly lowers the bar.
"""
import math

import pytest

import calibration_gate as gate
import forecast_monitor


def test_the_bar_is_the_one_that_was_written_down_before_any_result():
    assert gate.MIN_EFFECTIVE_OBSERVATIONS == 1314
    assert gate.FAMILY_WISE_ERROR == 0.05
    assert gate.CELLS == 18
    assert gate.PER_CELL_ALPHA == pytest.approx(0.05 / 18)
    assert gate.WINDOW_DAYS == 365
    assert gate.HORIZON_CANDLES == 3


def test_break_even_is_the_cost_adjusted_coin_flip_not_a_coin_flip():
    assert gate.break_even_hit_rate(0.0) == pytest.approx(0.5)
    assert gate.break_even_hit_rate(0.02) == pytest.approx(0.51)
    assert gate.break_even_hit_rate(0.10) == pytest.approx(0.55)
    assert gate.break_even_hit_rate(0.30) == pytest.approx(0.65)
    # Asymmetric outcomes: (L + c) / (W + L).
    assert gate.break_even_hit_rate(0.05, win_r=2.0, loss_r=1.0) == pytest.approx(0.35)
    with pytest.raises(ValueError):
        gate.break_even_hit_rate(-0.01)
    with pytest.raises(ValueError):
        gate.break_even_hit_rate(0.05, win_r=0)


def test_the_one_sided_exact_binomial_tail_matches_the_arithmetic():
    # P(X >= 9) for X ~ Binomial(10, 0.5) is 11/1024.
    assert gate.binomial_tail(9, 10, 0.5) == pytest.approx(11 / 1024, rel=1e-12)
    assert gate.binomial_tail(0, 10, 0.5) == pytest.approx(1.0)
    assert gate.binomial_tail(11, 10, 0.5) == pytest.approx(0.0)
    # A perfect run of 10 at a 0.5 null is 1/1024, still far above the per-cell alpha.
    assert gate.binomial_tail(10, 10, 0.5) == pytest.approx(1 / 1024, rel=1e-12)


def rows(hits, misses, interval=300, horizon=3, step_bars=3):
    """Rows spaced so their scoring windows do not overlap.

    A miss is a forecast that pointed up while the market went down: a correctly called
    down move would be a hit, which is the mistake this helper exists to avoid.
    """
    out = []
    start = 1_700_000_000
    for index in range(hits + misses):
        origin_ts = start + index * step_bars * interval
        hit = index < hits
        out.append({
            "origin_close": 1.0,
            "forecast_close": 1.001,
            "actual_close": 1.001 if hit else 0.999,
            "target_timestamp": origin_ts + horizon * interval,
            "horizon_candles": horizon,
        })
    return out


def test_a_small_sample_blocks_even_when_every_call_is_right():
    result = gate.evaluate_rows(rows(60, 0), 0.05, 300)
    assert result["state"] == gate.INSUFFICIENT_EVIDENCE
    assert result["allowed"] is False
    assert result["effective_observations"] == 60


def test_enough_observations_at_the_break_even_rate_are_rejected():
    result = gate.evaluate_rows(rows(690, 624), 0.05, 300)
    assert result["effective_observations"] == 1314
    assert result["hit_rate"] == pytest.approx(0.525, abs=0.001)
    assert result["state"] == gate.STATISTICALLY_REJECTED
    assert result["allowed"] is False


def test_a_clear_edge_over_the_break_even_rate_is_allowed():
    result = gate.evaluate_rows(rows(800, 514), 0.05, 300)
    assert result["effective_observations"] == 1314
    assert result["state"] == gate.ALLOWED
    assert result["allowed"] is True
    assert result["p_value"] <= gate.PER_CELL_ALPHA


def test_overlapping_windows_are_dropped_before_the_test():
    overlapping = rows(800, 514, step_bars=1)  # a new forecast every bar, 3-bar horizon
    kept = gate.non_overlapping(overlapping, 300, 3)
    assert len(kept) < len(overlapping)
    result = gate.evaluate_rows(overlapping, 0.05, 300)
    assert result["effective_observations"] == len(kept)


def test_an_unmeasured_cost_blocks_rather_than_assumes_a_cheap_spread(monkeypatch):
    monkeypatch.setattr(gate, "cost_per_r", lambda instrument, timeframe: None)
    monkeypatch.setattr(forecast_monitor, "resolved_engine_observations",
                        lambda *a, **k: rows(800, 514))
    result = gate.evaluate("chronos_3_mini", "EURUSD", "5m")
    assert result["state"] == gate.NO_COST_MEASUREMENT
    assert result["allowed"] is False


def test_no_observations_blocks(monkeypatch):
    monkeypatch.setattr(gate, "cost_per_r", lambda instrument, timeframe: 0.05)
    monkeypatch.setattr(forecast_monitor, "resolved_engine_observations",
                        lambda *a, **k: [])
    result = gate.evaluate("chronos_3_mini", "EURUSD", "5m")
    assert result["state"] == gate.NO_OBSERVATIONS
    assert result["allowed"] is False


def test_single_engine_forecasts_are_journaled_and_scoreable(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "forecast_monitor.sqlite3"))
    import time
    now = int(time.time())
    interval = 300
    # 514 closed candles ending well in the past, so the origin candle has closed.
    candles = [{"timestamp": now - 900 - (513 - i) * interval, "open": 1.0, "high": 1.001,
                "low": 0.999, "close": 1.0, "volume": 0.0} for i in range(514)]
    engine = {"engine_id": "chronos_3_mini", "forecast_close": [1.0001, 1.0002, 1.0003]}
    written = forecast_monitor.record_single_engine_forecasts(
        symbol="EURUSD", timeframe="5m", candles=candles, engine=engine, account_mode="demo")
    assert written["recorded"] == 3
    again = forecast_monitor.record_single_engine_forecasts(
        symbol="EURUSD", timeframe="5m", candles=candles, engine=engine, account_mode="demo")
    assert again["recorded"] == 0
    stored = forecast_monitor.resolved_engine_observations(
        "chronos_3_mini", "EURUSD", "5m", horizon=3, since=now - 86400)
    assert stored == []  # written, but not resolved yet: the target candle has not arrived
    with forecast_monitor._connect() as conn:
        kinds = {row["record_kind"] for row in conn.execute(
            "SELECT record_kind FROM forecast_observations")}
    assert kinds == {"demo_single_engine"}
