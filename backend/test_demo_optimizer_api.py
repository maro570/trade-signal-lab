from fastapi.testclient import TestClient
import main


def test_demo_optimizer_proposals_are_read_only_and_require_admin(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "o" * 40)
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "learning.sqlite3"))
    monkeypatch.setenv("TSL_STRATEGY_CONFIG_DB_PATH", str(tmp_path / "strategy.sqlite3"))
    client = TestClient(main.app)
    assert client.get("/ai/supervisor/optimization/proposals").status_code == 403
    response = client.get("/ai/supervisor/optimization/proposals",
        headers={"X-Admin-Token": "o" * 40})
    assert response.status_code == 200
    data = response.json()
    assert data["account_mode"] == "demo"
    assert data["automatic_changes_applied"] is False
    assert data["user_approval_required"] is True
    assert data["real_trading_enabled"] is False
    assert data["current_config_revision"] == 0
    assert all(item["action"] == "hold_insufficient_or_mixed_segment_evidence"
               for item in data["suggestions"])


def test_demo_proposals_state_that_closed_trade_strategy_learning_is_blocked(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "o" * 40)
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "learning.sqlite3"))
    monkeypatch.setenv("TSL_STRATEGY_CONFIG_DB_PATH", str(tmp_path / "strategy.sqlite3"))
    client = TestClient(main.app)
    response = client.get("/ai/supervisor/optimization/proposals",
                          headers={"X-Admin-Token": "o" * 40})
    assert response.status_code == 200
    status = response.json()["strategy_learning"]
    assert status["status"] == "blocked"
    assert status["blocker"] == "broker_cost_sign_and_currency_semantics_unverified"
    assert status["closed_demo_trades"] == 0
    assert status["minimum_closed_trades_per_strategy"] == 30
    assert status["minimum_observed_days"] == 7
    assert status["forward_signals_used_for_demo_strategy_weights"] is False
