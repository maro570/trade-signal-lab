import central_ai_controller


def test_controller_reports_all_engines_and_strategies_without_execution(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(tmp_path / "engines.sqlite3"))
    monkeypatch.setenv("TSL_STRATEGY_CONFIG_DB_PATH", str(tmp_path / "strategies.sqlite3"))
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "learning.sqlite3"))
    result = central_ai_controller.status()
    assert result["controller"] == "central_ai_supervisor"
    assert result["engine_count"] == len(central_ai_controller.engine_config_store.ENGINE_IDS)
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



def test_real_controller_status_uses_only_real_forward_evidence_blockers(tmp_path, monkeypatch):
    import forecast_monitor
    import local_ai_tools
    import strategy_forward_monitor

    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(tmp_path / "engines.sqlite3"))
    monkeypatch.setenv("TSL_STRATEGY_CONFIG_DB_PATH", str(tmp_path / "strategies.sqlite3"))
    monkeypatch.setattr(local_ai_tools, "dispatch_tool", lambda *args, **kwargs: {
        "ok": True,
        "evidence_blockers": ["no_cost_inclusive_closed_demo_outcomes"],
        "pending_proposals": [
            {"proposal_id": "demo-proposal", "account_mode": "demo"},
            {"proposal_id": "real-proposal", "account_mode": "real"},
        ],
    })
    monkeypatch.setattr(forecast_monitor, "performance_report", lambda **kwargs: {
        "metrics": {"samples": 8, "directional_samples": 0, "non_directional_samples": 8},
        "pending_observations": 0, "unverified_legacy_observations": 4,
        "model_diagnostics": {},
    })
    monkeypatch.setattr(strategy_forward_monitor, "performance_report", lambda **kwargs: {
        "account_mode": "real", "resolved_samples": 0, "non_directional_samples": 5,
        "pending_samples": 0, "results": [],
    })

    result = central_ai_controller.status("real")

    assert result["account_mode"] == "real"
    assert result["pending_proposals"] == [{"proposal_id": "real-proposal", "account_mode": "real"}]
    assert "no_cost_inclusive_closed_demo_outcomes" not in result["evidence_blockers"]
    assert "no_verified_complete_eight_engine_forecasts" in result["evidence_blockers"]
    assert "no_directional_strategy_forward_evidence" in result["evidence_blockers"]
    assert result["forward_engine_evidence"]["unverified_legacy_samples"] == 4



def test_controller_initializes_forecast_evidence_before_local_ai_status_read(tmp_path, monkeypatch):
    import forecast_monitor
    import local_ai_tools
    import strategy_forward_monitor

    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(tmp_path / "engines.sqlite3"))
    monkeypatch.setenv("TSL_STRATEGY_CONFIG_DB_PATH", str(tmp_path / "strategies.sqlite3"))
    initialized = {"forecast": False, "strategy": False}

    def forecast_report(**kwargs):
        initialized["forecast"] = True
        return {"metrics": {"samples": 0, "directional_samples": 0,
                            "non_directional_samples": 0},
                "pending_observations": 0, "unverified_legacy_observations": 0,
                "model_diagnostics": {}}

    def strategy_report(**kwargs):
        initialized["strategy"] = True
        return {"account_mode": "demo", "resolved_samples": 0,
                "non_directional_samples": 0, "pending_samples": 0, "results": []}

    def learning_status(*args, **kwargs):
        assert initialized["forecast"] is True
        assert initialized["strategy"] is True
        return {"ok": True, "pending_proposals": [], "evidence_blockers": []}

    monkeypatch.setattr(forecast_monitor, "performance_report", forecast_report)
    monkeypatch.setattr(strategy_forward_monitor, "performance_report", strategy_report)
    monkeypatch.setattr(local_ai_tools, "dispatch_tool", learning_status)

    result = central_ai_controller.status("demo")

    assert result["account_mode"] == "demo"
    assert result["forward_engine_evidence"]["directional_samples"] == 0
