import pytest

import agent_orchestrator


def _advance_to_approval(run_id):
    result = None
    for _ in range(6):
        result = agent_orchestrator.advance_run(run_id)
    return result


def test_workflow_persists_progress_and_emits_agui_shaped_events(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "workflow.sqlite3"))
    started = agent_orchestrator.start_run(
        account_mode="demo", instrument="EURUSD", timeframe="5m"
    )
    run_id = started["run"]["run_id"]
    assert started["event"]["type"] == "RUN_STARTED"
    assert started["event"]["stage"] == "data_fetch"
    assert started["broker_execution"] is False

    pending = _advance_to_approval(run_id)
    assert pending["run"]["current_stage"] == "awaiting_approval"
    assert pending["run"]["status"] == "awaiting_approval"
    assert pending["approval_required"] is True
    assert pending["broker_execution"] is False

    saved = agent_orchestrator.get_run(run_id)
    assert len(saved["events"]) == 7
    assert saved["real_trading_enabled"] is False


def test_workflow_requires_explicit_demo_approval_and_never_executes_orders(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "workflow.sqlite3"))
    started = agent_orchestrator.start_run(
        account_mode="demo", instrument="GBPUSD", timeframe="1h"
    )
    run_id = started["run"]["run_id"]
    _advance_to_approval(run_id)

    with pytest.raises(ValueError, match="explicit_approval_required"):
        agent_orchestrator.advance_run(run_id)

    decision = agent_orchestrator.decide_approval(run_id, "approved")
    assert decision["run"]["status"] == "completed"
    assert decision["event"]["type"] == "APPROVAL_GRANTED"
    assert decision["broker_execution"] is False


def test_real_workflow_is_blocked_at_approval_and_cannot_be_approved(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "workflow.sqlite3"))
    started = agent_orchestrator.start_run(
        account_mode="real", instrument="EURUSD", timeframe="15m"
    )
    run_id = started["run"]["run_id"]
    _advance_to_approval(run_id)

    with pytest.raises(ValueError, match="real_account_execution_disabled"):
        agent_orchestrator.decide_approval(run_id, "approved")
    assert agent_orchestrator.get_run(run_id)["run"]["status"] == "awaiting_approval"


def test_workflow_rejects_daily_and_invalid_instruments(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "workflow.sqlite3"))
    with pytest.raises(ValueError, match="unsupported_timeframe"):
        agent_orchestrator.start_run(account_mode="demo", instrument="EURUSD", timeframe="1d")
    with pytest.raises(ValueError, match="invalid_instrument"):
        agent_orchestrator.start_run(account_mode="demo", instrument="../../etc", timeframe="5m")


def test_workflow_terminal_states_cannot_be_advanced(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "workflow.sqlite3"))
    started = agent_orchestrator.start_run(
        account_mode="demo", instrument="EURUSD", timeframe="1h"
    )
    blocked = agent_orchestrator.advance_run(started["run"]["run_id"], outcome="blocked")
    assert blocked["run"]["status"] == "blocked"
    with pytest.raises(ValueError, match="workflow_run_already_terminal"):
        agent_orchestrator.advance_run(started["run"]["run_id"])
