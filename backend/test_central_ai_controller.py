import central_ai_controller


def test_controller_reports_all_engines_and_strategies_without_execution(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(tmp_path / "engines.sqlite3"))
    monkeypatch.setenv("TSL_STRATEGY_CONFIG_DB_PATH", str(tmp_path / "strategies.sqlite3"))
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "learning.sqlite3"))
    result = central_ai_controller.status()
    assert result["controller"] == "central_ai_supervisor"
    assert result["engine_count"] == 8
    assert result["strategy_count"] == 6
    assert result["engines"]["all_required_enabled"] is True
    assert result["real_data_used_for_learning"] is False
    assert result["automatic_configuration_changes"] is False
    assert result["broker_execution"] is False


def test_controller_does_not_propose_changes_without_demo_evidence(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(tmp_path / "engines.sqlite3"))
    monkeypatch.setenv("TSL_STRATEGY_CONFIG_DB_PATH", str(tmp_path / "strategies.sqlite3"))
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "learning.sqlite3"))
    result = central_ai_controller.create_demo_proposal()
    assert result["created"] is False
    assert result["reason"] == "demo_evidence_does_not_qualify"
    assert result["real_data_used"] is False
    assert result["broker_execution"] is False


def test_approved_demo_proposal_applies_only_strategy_revision(tmp_path, monkeypatch):
    import engine_config_store
    import learning_approval_store
    import strategy_config_store

    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(tmp_path / "engines.sqlite3"))
    monkeypatch.setenv("TSL_STRATEGY_CONFIG_DB_PATH", str(tmp_path / "strategies.sqlite3"))
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "learning.sqlite3"))
    engines = engine_config_store.get_config()
    strategies = strategy_config_store.get_config()
    candidate = {"global": strategies["global"],
                 "strategies": {key: dict(value) for key, value in strategies["strategies"].items()}}
    candidate["strategies"]["ema_directional_efficiency_trend"]["minimum_strength"] = 2
    proposal = learning_approval_store.create_proposal(
        strategy_revision=strategies["revision"], engine_revision=engines["revision"],
        strategy_config=candidate,
        engine_config={"global": engines["global"], "engines": engines["engines"]},
        evidence={"account_mode": "demo", "real_data_used": False,
                  "source": "cost_inclusive_closed_demo_trade_outcomes"},
    )
    result = central_ai_controller.review_demo_proposal(proposal["proposal_id"], "approved")
    assert result["configuration_applied"] is True
    assert result["broker_execution"] is False
    assert result["real_trading_enabled"] is False
    assert strategy_config_store.get_config()["strategies"]["ema_directional_efficiency_trend"]["minimum_strength"] == 2


def test_stale_demo_proposal_cannot_overwrite_newer_strategy_config(tmp_path, monkeypatch):
    import engine_config_store
    import learning_approval_store
    import strategy_config_store

    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(tmp_path / "engines.sqlite3"))
    monkeypatch.setenv("TSL_STRATEGY_CONFIG_DB_PATH", str(tmp_path / "strategies.sqlite3"))
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "learning.sqlite3"))
    engines = engine_config_store.get_config()
    strategies = strategy_config_store.get_config()
    proposal = learning_approval_store.create_proposal(
        strategy_revision=strategies["revision"], engine_revision=engines["revision"],
        strategy_config={"global": strategies["global"], "strategies": strategies["strategies"]},
        engine_config={"global": engines["global"], "engines": engines["engines"]},
        evidence={"account_mode": "demo", "real_data_used": False,
                  "source": "cost_inclusive_closed_demo_trade_outcomes"},
    )
    candidate = {"global": strategies["global"],
                 "strategies": {key: dict(value) for key, value in strategies["strategies"].items()}}
    candidate["strategies"]["ema_directional_efficiency_trend"]["weight"] = 1.1
    strategy_config_store.save_config(candidate, expected_revision=strategies["revision"], reason="manual_update")
    try:
        central_ai_controller.review_demo_proposal(proposal["proposal_id"], "approved")
        assert False, "stale proposal must not be applied"
    except ValueError as exc:
        assert "stale_revision" in str(exc)
    assert learning_approval_store.get_proposal(proposal["proposal_id"])["status"] == "stale"
