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
    assert not (tmp_path / "engines.sqlite3").exists()
    assert not (tmp_path / "strategies.sqlite3").exists()
    assert not (tmp_path / "learning.sqlite3").exists()


def test_controller_exposes_existing_approval_status_without_duplicate_proposal_api(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(tmp_path / "engines.sqlite3"))
    monkeypatch.setenv("TSL_STRATEGY_CONFIG_DB_PATH", str(tmp_path / "strategies.sqlite3"))
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "learning.sqlite3"))

    result = central_ai_controller.status()

    # Proposal creation remains in the existing learning-approval subsystem.
    assert not hasattr(central_ai_controller, "create_demo_proposal")
    assert result["pending_proposals"] == []
    assert result["pending_approval_count"] == 0
    assert result["real_data_used_for_learning"] is False
    assert result["automatic_configuration_changes"] is False
    assert result["broker_execution"] is False
