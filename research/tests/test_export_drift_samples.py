import pytest
from research.export_drift_samples import export_samples

def _rows():
    rows = []
    for mode in ("demo", "real"):
        for index in range(40):
            rows.append({"account_mode": mode, "ensemble_complete": 1, "symbol": "EURUSD",
                "timeframe": "5m", "horizon_candles": 1, "market_regime": "trend",
                "model": "Chronos-2", "origin_close": 1.1, "forecast_close": 1.101,
                "actual_close": 1.102, "target_timestamp": 1000 + index})
    rows.append({**rows[0], "ensemble_complete": 0, "target_timestamp": 1001})
    rows.append({**rows[0], "target_timestamp": 5000})
    return rows

def test_drift_export_keeps_account_and_cohort_separate():
    result = export_samples(_rows(), account_mode="demo", symbol="eurusd", timeframe="5m",
        horizon_candles=1, market_regime="trend", model="chronos_2", start_ts=1000, end_ts=1040)
    assert len(result) == 40
    assert {row["account_mode"] for row in result} == {"demo"}
    assert {row["model"] for row in result} == {"chronos_2"}
    assert all(row["direction_correct"] == 1 for row in result)
    assert result[0]["target_timestamp"] == 1000 and result[-1]["target_timestamp"] == 1039

def test_drift_export_requires_valid_account_and_minimum_matured_samples():
    with pytest.raises(ValueError, match="at_least_30"):
        export_samples(_rows(), account_mode="real", symbol="EURUSD", timeframe="5m",
            horizon_candles=1, market_regime="trend", model="chronos_2", start_ts=1000, end_ts=1020)
    with pytest.raises(ValueError, match="account_mode_must_be_demo_or_real"):
        export_samples(_rows(), account_mode="all", symbol="EURUSD", timeframe="5m",
            horizon_candles=1, market_regime="trend", model="chronos_2", start_ts=1000, end_ts=1040)
