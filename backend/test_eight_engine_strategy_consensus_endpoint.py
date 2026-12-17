from fastapi.testclient import TestClient

import central_ai_controller
import eight_engine_runtime
import strategy_engine
from main import app
from engine_capacity import CAPACITY_ENGINE_IDS


def _candles(count=512):
    return [
        {
            "timestamp": 1_700_000_000 + i * 60,
            "open": 1.1 + i * 0.000001,
            "high": 1.101 + i * 0.000001,
            "low": 1.099 + i * 0.000001,
            "close": 1.1005 + i * 0.000001,
            "volume": 10,
        }
        for i in range(count)
    ]


def _engines(direction="BUY"):
    ids = (
        CAPACITY_ENGINE_IDS
    )
    source = {"instrument": "EURUSD", "timeframe": "1m", "candle_timestamp": 1700000000,
              "candle_count": 512, "config_revision": 0, "finished_at": "2026-12-14T18:00:00+00:00"}
    return {
        "source": source,
        "execution": "research_only_no_orders_sent",
        "engines_expected": len(CAPACITY_ENGINE_IDS),
        "engines_succeeded": len(CAPACITY_ENGINE_IDS),
        "minimum_active_engines": len(CAPACITY_ENGINE_IDS),
        "active_engine_ids": list(ids),
        "complete": True,
        "engines": [{"engine_id": name, "source": dict(source)} for name in ids],
        "failures": [],
        "research_direction": direction,
        "live_eligible": False,
    }


def _strategies(direction="BUY", regime="trend"):
    return {
        "direction": direction,
        "market_regime": regime,
        "agreement_ratio": 0.8,
        "score": 5,
        "score_interpretation": "rule_confluence_points_not_probability",
    }


def test_consensus_endpoint_integrates_both_layers_and_remains_research_only(monkeypatch):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "x" * 48)
    monkeypatch.setattr(
        eight_engine_runtime, "run_eight_engine_ensemble",
        lambda *args, **kwargs: _engines(),
    )
    monkeypatch.setattr(
        strategy_engine, "evaluate_strategies",
        lambda *args, **kwargs: _strategies(),
    )
    response = TestClient(app).post(
        "/research/eight-engine-strategy-consensus",
        headers={"X-Admin-Token": "x" * 48},
        json={
            "symbol": "EURUSD",
            "timeframe": "1m",
            "candles": _candles(),
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["consensus"]["direction"] == "BUY"
    assert body["consensus"]["consensus_status"] == "aligned_research_signal"
    assert body["eight_engine_ensemble"]["engines_succeeded"] == len(CAPACITY_ENGINE_IDS)
    assert body["six_strategy_ensemble"]["market_regime"] == "trend"
    assert body["execution"] == "research_only_no_orders_sent"
    assert body["central_controller"]["controller"] == "central_ai_supervisor"
    assert body["central_controller"]["engine_count"] == len(central_ai_controller.engine_config_store.ENGINE_IDS)
    assert body["central_controller"]["strategy_count"] == 6
    assert body["central_controller"]["fusion_fail_closed"] is True
    assert body["central_controller"]["broker_execution"] is False
    assert body["consensus"]["live_eligible"] is False


def test_consensus_endpoint_waits_when_strategy_layer_disagrees(monkeypatch):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "x" * 48)
    monkeypatch.setattr(
        eight_engine_runtime, "run_eight_engine_ensemble",
        lambda *args, **kwargs: _engines("BUY"),
    )
    monkeypatch.setattr(
        strategy_engine, "evaluate_strategies",
        lambda *args, **kwargs: _strategies("SELL"),
    )
    response = TestClient(app).post(
        "/research/eight-engine-strategy-consensus",
        headers={"X-Admin-Token": "x" * 48},
        json={
            "symbol": "EURUSD",
            "timeframe": "1m",
            "candles": _candles(),
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["consensus"]["direction"] == "WAIT"
    assert "engine_strategy_direction_disagreement" in response.json()["consensus"]["blockers"]


def test_consensus_endpoint_rejects_missing_admin_token(monkeypatch):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "x" * 48)
    response = TestClient(app).post(
        "/research/eight-engine-strategy-consensus",
        json={
            "symbol": "EURUSD",
            "timeframe": "1m",
            "candles": _candles(),
        },
    )
    assert response.status_code == 403


def test_consensus_endpoint_requires_512_candles(monkeypatch):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "x" * 48)
    response = TestClient(app).post(
        "/research/eight-engine-strategy-consensus",
        headers={"X-Admin-Token": "x" * 48},
        json={
            "symbol": "EURUSD",
            "timeframe": "1m",
            "candles": _candles(511),
        },
    )
    assert response.status_code == 422
