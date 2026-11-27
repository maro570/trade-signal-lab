from types import SimpleNamespace
import pytest
from forecast_evaluation import run_forecast_evaluation, _score


def candles(n=80):
    rows=[]
    price=100.0
    for i in range(n):
        price += (0.15 if i % 3 else -0.04)
        rows.append(SimpleNamespace(open=price-0.02, high=price+0.05, low=price-0.05,
                                    close=price, timestamp=1_700_000_000+i*60))
    return rows


def test_rolling_origin_reports_all_dependency_free_baselines():
    report=run_forecast_evaluation(candles(), "1m", horizon=2, max_origins=5)
    expected={"last_value", "recent_drift", "median_return_drift", "damped_trend", "ema_momentum"}
    assert expected.issubset(report["metrics"])
    assert all(report["metrics"][name]["samples"] > 0 for name in expected)
    assert report["origin_count"] == 5
    assert report["execution"] == "paper_only"


def test_directional_accuracy_is_scored_against_origin_close():
    report=_score([(102, 103, 100), (98, 97, 100), (101, 99, 100)])
    assert report["directional_accuracy_pct"] == pytest.approx(66.6667)


def test_forecast_evaluation_rejects_bad_horizon():
    with pytest.raises(ValueError):
        run_forecast_evaluation(candles(), "1m", horizon=13)


def test_forecast_evaluation_rejects_unsupported_timeframe():
    with pytest.raises(ValueError):
        run_forecast_evaluation(candles(), "30s")


def test_damped_holt_forecast_runs_without_optional_ml_packages():
    from holt_forecast import run_holt_forecast
    report = run_holt_forecast(candles(90), "1m", prediction_length=4)
    assert len(report["forecast"]) == 4
    assert report["forecast"][-1]["forecast_close"] > 0
    assert report["execution"] == "paper_only"


def test_damped_holt_rejects_nonpositive_prices():
    from holt_forecast import run_holt_forecast
    bad = candles(40)
    bad[-1].close = 0
    with pytest.raises(ValueError):
        run_holt_forecast(bad, "1m")


def test_holt_endpoint_is_research_only():
    from fastapi.testclient import TestClient
    from main import app
    payload = {
        "symbol": "TEST", "timeframe": "1m",
        "candles": [
            {"open": 100+i*0.1, "high": 100+i*0.1+0.1, "low": 100+i*0.1-0.1,
             "close": 100+i*0.1, "timestamp": 1700000000+i*60}
            for i in range(50)
        ],
        "prediction_length": 3,
    }
    response = TestClient(app).post("/research/holt-forecast", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["execution"] == "analysis_only"
    assert len(body["research"]["forecast"]) == 3


def test_forecast_monitor_persists_and_scores_observations(tmp_path, monkeypatch):
    from forecast_monitor import record_forecast, resolve_forecast, performance_report
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "monitor.sqlite3"))
    row = record_forecast(symbol="eur/usd", timeframe="1m", model="Damped_Holt",
                          horizon_candles=2, origin_close=100.0, forecast_close=102.0)
    assert row["symbol"] == "EUR/USD"
    assert row["actual_close"] is None
    resolved = resolve_forecast(row["id"], 101.0)
    assert resolved["actual_close"] == 101.0
    report = performance_report(symbol="EUR/USD", timeframe="1m", model="damped_holt")
    assert report["metrics"]["samples"] == 1
    assert report["metrics"]["mae"] == 1.0
    assert report["metrics"]["directional_accuracy_pct"] == 100.0
    assert report["pending_observations"] == 0
    assert report["execution"] == "paper_only"


def test_forecast_monitor_rejects_double_resolution(tmp_path, monkeypatch):
    from forecast_monitor import record_forecast, resolve_forecast
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "monitor.sqlite3"))
    row = record_forecast(symbol="TEST", timeframe="5m", model="baseline",
                          horizon_candles=1, origin_close=10.0, forecast_close=11.0)
    resolve_forecast(row["id"], 10.5)
    with pytest.raises(ValueError, match="already"):
        resolve_forecast(row["id"], 10.6)


def test_forecast_monitor_api_lifecycle(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from main import app
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "api-monitor.sqlite3"))
    client = TestClient(app)
    created = client.post("/research/forecast-observations", json={
        "symbol": "BTC/USD", "timeframe": "1m", "model": "last_value",
        "horizon_candles": 1, "origin_close": 50000, "forecast_close": 50020
    })
    assert created.status_code == 200
    forecast_id = created.json()["observation"]["id"]
    assert created.json()["execution"] == "analysis_only"
    resolved = client.put(f"/research/forecast-observations/{forecast_id}/actual",
                          json={"actual_close": 50010})
    assert resolved.status_code == 200
    report = client.get("/research/forecast-performance", params={"symbol": "BTC/USD"})
    assert report.status_code == 200
    assert report.json()["metrics"]["samples"] == 1
    assert client.put(f"/research/forecast-observations/{forecast_id}/actual",
                      json={"actual_close": 50011}).status_code == 409


def test_holt_endpoint_can_opt_in_to_forecast_monitoring(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from main import app
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "opt-in-monitor.sqlite3"))
    payload = {
        "symbol": "TEST", "timeframe": "1m", "record_observation": True,
        "candles": [
            {"open": 100+i*0.1, "high": 100+i*0.1+0.1, "low": 100+i*0.1-0.1,
             "close": 100+i*0.1, "timestamp": 1700000000+i*60}
            for i in range(50)
        ],
        "prediction_length": 3,
    }
    response = TestClient(app).post("/research/holt-forecast", json=payload)
    assert response.status_code == 200
    observation = response.json()["observation"]
    assert observation["model"] == "damped_holt_trend_grid_search"
    assert observation["horizon_candles"] == 3
    assert observation["target_timestamp"] == 1700000000 + 49*60 + 3*60
    assert observation["actual_close"] is None


def test_holt_endpoint_does_not_persist_by_default(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from main import app
    from forecast_monitor import performance_report
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "default-monitor.sqlite3"))
    payload = {
        "symbol": "TEST", "timeframe": "1m",
        "candles": [
            {"open": 100+i*0.1, "high": 100+i*0.1+0.1, "low": 100+i*0.1-0.1,
             "close": 100+i*0.1, "timestamp": 1700000000+i*60}
            for i in range(50)
        ],
        "prediction_length": 2,
    }
    response = TestClient(app).post("/research/holt-forecast", json=payload)
    assert response.status_code == 200
    assert response.json()["observation"] is None
    assert performance_report(symbol="TEST")["pending_observations"] == 0


def test_forecast_monitor_regime_breakdowns_and_utc_periods(tmp_path, monkeypatch):
    from forecast_monitor import record_forecast, resolve_forecast, performance_report
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "regime-monitor.sqlite3"))
    first = record_forecast(symbol="EUR/USD", timeframe="1m", model="holt",
                            horizon_candles=1, origin_close=100, forecast_close=102,
                            market_regime="trend")
    second = record_forecast(symbol="EUR/USD", timeframe="5m", model="chronos",
                             horizon_candles=2, origin_close=100, forecast_close=98,
                             market_regime="range")
    resolve_forecast(first["id"], 101)
    resolve_forecast(second["id"], 99)
    report = performance_report(symbol="EUR/USD")
    assert report["metrics"]["samples"] == 2
    assert {x["group"] for x in report["breakdowns"]["by_market_regime"]} == {"trend", "range"}
    assert {x["group"] for x in report["breakdowns"]["by_model"]} == {"holt", "chronos"}
    assert len(report["breakdowns"]["daily_utc"]) == 1
    assert len(report["breakdowns"]["weekly_utc"]) == 1
    filtered = performance_report(symbol="EUR/USD", market_regime="trend")
    assert filtered["metrics"]["samples"] == 1
    assert filtered["records"][0]["market_regime"] == "trend"


def test_forecast_monitor_additive_migration_preserves_legacy_rows(tmp_path, monkeypatch):
    import sqlite3
    from forecast_monitor import initialize_store, performance_report
    db = tmp_path / "legacy.sqlite3"
    monkeypatch.setenv("TSL_RESEARCH_DB", str(db))
    with sqlite3.connect(db) as conn:
        conn.execute("""CREATE TABLE forecast_observations (
            id INTEGER PRIMARY KEY AUTOINCREMENT, created_at INTEGER NOT NULL,
            symbol TEXT NOT NULL, timeframe TEXT NOT NULL, model TEXT NOT NULL,
            horizon_candles INTEGER NOT NULL, origin_close REAL NOT NULL,
            forecast_close REAL NOT NULL, target_timestamp INTEGER,
            actual_close REAL, resolved_at INTEGER)""")
        conn.execute("INSERT INTO forecast_observations VALUES(1,1700000000,'EUR/USD','1m','holt',1,100,101,NULL,101,1700000060)")
    initialize_store()
    report = performance_report()
    assert report["metrics"]["samples"] == 1
    assert report["records"][0]["market_regime"] == "unknown"


def test_forecast_model_leaderboard_requires_sample_floor_and_detects_drift(tmp_path, monkeypatch):
    from forecast_monitor import record_forecast, resolve_forecast, performance_report
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "model-health.sqlite3"))
    # Forty observations per model: one remains accurate, the other deteriorates.
    for i in range(40):
        stable = record_forecast(symbol="EUR/USD", timeframe="1m", model="stable_model",
                                 horizon_candles=1, origin_close=100, forecast_close=101)
        resolve_forecast(stable["id"], 101)
        changing = record_forecast(symbol="EUR/USD", timeframe="1m", model="changing_model",
                                   horizon_candles=1, origin_close=100, forecast_close=101)
        resolve_forecast(changing["id"], 101 if i < 20 else 99)
    report = performance_report(symbol="EUR/USD", minimum_samples=30, recent_window=20)
    diagnostics = report["model_diagnostics"]
    assert [item["model"] for item in diagnostics["leaderboard"] if item["rank"] == 1] == ["stable_model"]
    health = {item["model"]: item for item in diagnostics["model_health"]}
    assert health["stable_model"]["status"] == "no_clear_deterioration"
    assert health["changing_model"]["status"] == "degraded"
    assert diagnostics["ranking_scope_warning"].startswith("Compare only within")


def test_forecast_model_ranking_marks_small_samples_ineligible(tmp_path, monkeypatch):
    from forecast_monitor import record_forecast, resolve_forecast, performance_report
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "small-sample.sqlite3"))
    for _ in range(3):
        row = record_forecast(symbol="TEST", timeframe="1m", model="tiny_sample",
                              horizon_candles=1, origin_close=10, forecast_close=11)
        resolve_forecast(row["id"], 11)
    report = performance_report(symbol="TEST", minimum_samples=10, recent_window=5)
    item = report["model_diagnostics"]["leaderboard"][0]
    assert item["eligible"] is False
    assert item["rank"] is None
    assert item["reason"] == "insufficient_samples"
    assert report["model_diagnostics"]["model_health"][0]["status"] == "insufficient_history"


def test_forecast_performance_api_validates_diagnostic_parameters(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from main import app
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "api-diagnostics.sqlite3"))
    client = TestClient(app)
    response = client.get("/research/forecast-performance", params={"minimum_samples": 5})
    assert response.status_code == 422
    response = client.get("/research/forecast-performance", params={"recent_window": 101})
    assert response.status_code == 422
    response = client.get("/research/forecast-performance", params={"minimum_samples": 15, "recent_window": 8})
    assert response.status_code == 200
    assert response.json()["model_diagnostics"]["minimum_samples_for_ranking"] == 15


def test_forecast_performance_can_filter_and_break_down_by_horizon(tmp_path, monkeypatch):
    from forecast_monitor import record_forecast, resolve_forecast, performance_report
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "horizon-filter.sqlite3"))
    for horizon in (1, 3):
        row = record_forecast(symbol="EUR/USD", timeframe="1m", model="holt",
                              horizon_candles=horizon, origin_close=100, forecast_close=101)
        resolve_forecast(row["id"], 101)
    report = performance_report(symbol="EUR/USD")
    assert {item["group"] for item in report["breakdowns"]["by_horizon_candles"]} == {"1", "3"}
    filtered = performance_report(symbol="EUR/USD", horizon_candles=3)
    assert filtered["metrics"]["samples"] == 1
    assert filtered["records"][0]["horizon_candles"] == 3


def test_forecast_performance_api_rejects_invalid_horizon_filter(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from main import app
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "api-horizon.sqlite3"))
    response = TestClient(app).get("/research/forecast-performance", params={"horizon_candles": 13})
    assert response.status_code == 422


def test_oos_validation_uses_chronological_holdout_and_reports_bias():
    from oos_validation import run_oos_validation
    report = run_oos_validation(candles(100), "1m", horizon=2, max_origins=8)
    assert report["split"]["method"] == "chronological"
    assert report["split"]["development_candles"] == 70
    assert report["holdout_origin_count"] >= 3
    assert report["metrics"]["last_value"]["samples"] == report["holdout_origin_count"]
    assert report["metrics"]["last_value"]["prediction_bias"] in {
        "overpredicting", "underpredicting", "approximately_unbiased"}
    assert "No random shuffle" in report["leakage_controls"][0]
    assert report["execution"] == "paper_only"


def test_oos_validation_rejects_too_short_history_and_invalid_split():
    from oos_validation import run_oos_validation
    with pytest.raises(ValueError, match="At least"):
        run_oos_validation(candles(40), "1m")
    with pytest.raises(ValueError, match="train_fraction"):
        run_oos_validation(candles(100), "1m", train_fraction=0.5)


def test_oos_validation_api_is_research_only():
    from fastapi.testclient import TestClient
    from main import app
    payload = {
        "symbol": "TEST", "timeframe": "1m",
        "candles": [
            {"open": 100+i*0.1, "high": 100+i*0.1+0.1, "low": 100+i*0.1-0.1,
             "close": 100+i*0.1, "timestamp": 1700000000+i*60}
            for i in range(100)
        ],
        "horizon": 2, "train_fraction": 0.7, "max_origins": 6,
    }
    response = TestClient(app).post("/research/forecast-oos-validation", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["execution"] == "analysis_only"
    assert body["research"]["split"]["holdout_candles"] == 30
    assert body["research"]["metrics"]["damped_holt"]["samples"] >= 3
