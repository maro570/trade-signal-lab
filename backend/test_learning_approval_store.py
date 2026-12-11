import pytest

import learning_approval_store


def test_learning_proposal_persists_pending_snapshot_and_explicit_decision(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "learning.sqlite3"))
    strategy = {"global": {"minimum_agreement": 0.67, "minimum_weighted_score": 3.0},
                "strategies": {"sample": {"weight": 1.0}}}
    engines = {"global": {"minimum_active_engines": 5}, "engines": {"sample": {"weight": 1.0}}}
    evidence = {"account_mode": "demo", "real_data_used": False}
    proposal = learning_approval_store.create_proposal(
        strategy_revision=2, engine_revision=3, strategy_config=strategy,
        engine_config=engines, evidence=evidence)
    assert proposal["status"] == "pending"
    assert proposal["strategy_config"] == strategy
    assert proposal["engine_config"] == engines
    assert proposal["evidence"]["real_data_used"] is False
    assert learning_approval_store.list_proposals()[0]["proposal_id"] == proposal["proposal_id"]

    rejected = learning_approval_store.decide(proposal["proposal_id"], "rejected", "not now")
    assert rejected["status"] == "rejected"
    assert learning_approval_store.list_proposals() == []
    approved = learning_approval_store.create_proposal(
        strategy_revision=2, engine_revision=3, strategy_config=strategy,
        engine_config=engines, evidence=evidence)
    assert learning_approval_store.decide(approved["proposal_id"], "approved")["status"] == "approved"
    assert learning_approval_store.list_proposals() == []
    with pytest.raises(ValueError, match="already_decided"):
        learning_approval_store.decide(proposal["proposal_id"], "approved")


def test_learning_proposal_requires_valid_decision_and_id(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "learning.sqlite3"))
    with pytest.raises(ValueError, match="invalid_proposal_id"):
        learning_approval_store.get_proposal("bad")
    with pytest.raises(ValueError, match="invalid_proposal_decision"):
        learning_approval_store.decide("0" * 32, "maybe")


def test_recent_proposal_cooldown_prevents_duplicate_prompts(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "learning.sqlite3"))
    strategy = {"global": {}, "strategies": {"sample": {"weight": 1.0}}}
    engines = {"global": {}, "engines": {"sample": {"weight": 1.0}}}
    proposal = learning_approval_store.create_proposal(
        strategy_revision=4, engine_revision=7, strategy_config=strategy,
        engine_config=engines, evidence={"account_mode": "demo", "real_data_used": False})
    assert learning_approval_store.has_recent_proposal(4, 7)
    assert not learning_approval_store.has_recent_proposal(5, 7)
    learning_approval_store.decide(proposal["proposal_id"], "rejected", "not now")
    assert learning_approval_store.has_recent_proposal(4, 7)
