import time

from forecast_monitor import (
    performance_report,
    record_engine_ensemble_forecasts,
)


def _candles(count=512, start=1_700_000_000):
    return [
        {"timestamp": start + i * 60, "open": 10.0, "high": 10.5,
         "low": 9.5, "close": 10.0 + i * 0.001}
        for i in range(count)
    ]


def test_engine_forecasts_are_journaled_once_and_resolved_on_future_closed_candle(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "forward.sqlite3"))
    candles = _candles()
    report = {"engines": [
        {"engine_id": "chronos_2", "forecast_close": [10.6, 10.7, 10.8]},
        {"engine_id": "tirex", "forecast_close": [10.5, 10.6, 10.7]},
    ]}

    first = record_engine_ensemble_forecasts(
        symbol="EURUSD", timeframe="1m", candles=candles, ensemble=report)
    second = record_engine_ensemble_forecasts(
        symbol="EURUSD", timeframe="1m", candles=candles, ensemble=report)

    assert first["recorded"] == 6
    assert second["recorded"] == 0
    assert second["duplicates_or_existing"] == 6

    target_ts = candles[-1]["timestamp"]
    future = [
        {"timestamp": target_ts + 60, "open": 10.5, "high": 10.6,
         "low": 10.4, "close": 10.55},
        {"timestamp": target_ts + 120, "open": 10.6, "high": 10.7,
         "low": 10.5, "close": 10.65},
        {"timestamp": target_ts + 180, "open": 10.7, "high": 10.9,
         "low": 10.6, "close": 10.75},
    ]
    # The future target candle is old enough to be closed in this deterministic test.
    assert time.time() > target_ts + 60
    resolved = record_engine_ensemble_forecasts(
        symbol="EURUSD", timeframe="1m",
        candles=candles + future, ensemble={"engines": []})
    assert resolved["resolved"] == 6

    chronos = performance_report(symbol="EURUSD", timeframe="1m", model="chronos_2",
                                  horizon_candles=3)
    assert chronos["metrics"]["samples"] == 1
    assert chronos["metrics"]["mae"] == 0.05
    one_step = performance_report(symbol="EURUSD", timeframe="1m", model="chronos_2",
                                  horizon_candles=1)
    assert one_step["metrics"]["samples"] == 1
    assert chronos["pending_observations"] == 0


def test_engine_forecast_journal_ignores_incomplete_engine_rows(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "partial.sqlite3"))
    result = record_engine_ensemble_forecasts(
        symbol="EURUSD", timeframe="5m", candles=_candles(),
        ensemble={"engines": [
            {"engine_id": "broken", "forecast_close": []},
            {"forecast_close": [10.1]},
            "invalid",
        ]})
    assert result["recorded"] == 0
    assert result["engines_seen"] == 3
