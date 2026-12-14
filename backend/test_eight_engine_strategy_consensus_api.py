from fastapi.testclient import TestClient
import main


def _candles(count=512):
    return [
        {"timestamp": 1_700_000_000 + i * 60, "open": 1.1, "high": 1.101,
         "low": 1.099, "close": 1.1 + i * 0.000001}
        for i in range(count)
    ]


def test_combined_consensus_requires_admin_token(monkeypatch):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "c" * 40)
    response = TestClient(main.app).post("/research/eight-engine-strategy-consensus", json={
        "symbol": "EURUSD", "timeframe": "5m", "mode": "forex", "candles": _candles()
    })
    assert response.status_code == 403


def test_combined_consensus_requires_512_candles(monkeypatch):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "d" * 40)
    response = TestClient(main.app).post(
        "/research/eight-engine-strategy-consensus",
        headers={"X-Admin-Token": "d" * 40},
        json={"symbol": "EURUSD", "timeframe": "5m", "mode": "forex", "candles": _candles(511)},
    )
    assert response.status_code == 422


def test_combined_consensus_runs_both_layers_and_never_sends_orders(monkeypatch):
    calls = {}
    monkeypatch.setenv("APP_CONFIG_TOKEN", "e" * 40)

    def fake_engines(candles, timeframe, prediction_length, engine_config=None, instrument=None):
        calls["engines"] = (len(candles), timeframe, prediction_length)
        calls["engine_config_received"] = isinstance(engine_config, dict)
        engine_ids = (
            "chronos_bolt_tiny", "chronos_2", "granite_ttm_r2", "kronos_mini",
            "toto_2_22m", "toto_2_4m", "tirex", "sundial_base_128m",
        )
        last_candle = candles[-1]
        candle_timestamp = int(last_candle.timestamp if hasattr(last_candle, "timestamp") else last_candle["timestamp"])
        source = {"instrument": instrument, "timeframe": timeframe,
                  "candle_timestamp": candle_timestamp, "candle_count": 512,
                  "config_revision": int(engine_config.get("revision", 0)),
                  "finished_at": "2026-12-14T18:00:00+00:00"}
        return {"complete": True, "engines_expected": 8, "engines_succeeded": 8,
                "minimum_active_engines": 8, "active_engine_ids": list(engine_ids),
                "engines": [{"engine_id": item, "source": dict(source)} for item in engine_ids],
                "source": source, "execution": "research_only_no_orders_sent",
                "failures": [], "research_direction": "BUY", "live_eligible": False}

    def fake_strategies(candles, timeframe, **kwargs):
        calls["strategies"] = (len(candles), timeframe)
        return {"direction": "BUY", "market_regime": "trend",
                "agreement_ratio": 0.8, "score": 5,
                "score_interpretation": "rule_confluence_points_not_probability"}

    monkeypatch.setattr("eight_engine_runtime.run_eight_engine_ensemble", fake_engines)
    monkeypatch.setattr("strategy_engine.evaluate_strategies", fake_strategies)
    response = TestClient(main.app).post(
        "/research/eight-engine-strategy-consensus",
        headers={"X-Admin-Token": "e" * 40},
        json={"symbol": "EURUSD", "timeframe": "5m", "mode": "forex", "candles": _candles()},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert calls == {
        "engines": (512, "5m", 3),
        "engine_config_received": True,
        "strategies": (512, "5m"),
    }
    assert body["consensus"]["direction"] == "BUY"
    assert body["consensus"]["live_eligible"] is False
    assert body["consensus"]["execution"] == "research_only_no_orders_sent"
    assert body["execution"] == "research_only_no_orders_sent"
