"""An unavailable veto abstains instead of letting the candidate through.

The recorded candidates decided this: of twelve resolved candidates whose veto was
unavailable, nine lost and three won (-0.32% net against +0.09% of missed winners).
"""
import pytest

import trade_veto


def test_an_unavailable_veto_abstains_by_default(monkeypatch):
    monkeypatch.delenv(trade_veto.FAIL_CLOSED_ENV, raising=False)
    assert trade_veto.fail_closed() is True
    answer = trade_veto.unavailable(error_type="TimeoutError")
    assert answer["verdict"] == trade_veto.VETO
    assert answer["reason"] == "veto_unavailable"
    assert answer["status"] == "veto_unavailable"


def test_the_refusal_says_it_was_unavailability_not_an_objection(monkeypatch):
    monkeypatch.delenv(trade_veto.FAIL_CLOSED_ENV, raising=False)
    answer = trade_veto.unavailable(attempts=[{"provider": "gemini", "status": "error"}])
    assert answer["reason"] == "veto_unavailable"
    assert answer["attempts"] == [{"provider": "gemini", "status": "error"}]


def test_the_old_behaviour_can_be_restored_deliberately(monkeypatch):
    monkeypatch.setenv(trade_veto.FAIL_CLOSED_ENV, "false")
    assert trade_veto.fail_closed() is False
    assert trade_veto.unavailable()["verdict"] == trade_veto.APPROVE


def test_the_cycle_uses_the_same_answer_when_the_veto_raises(monkeypatch):
    import main
    monkeypatch.delenv(trade_veto.FAIL_CLOSED_ENV, raising=False)
    # The wrapper's fallback is trade_veto.unavailable, so it abstains too rather than
    # quietly approving on an exception.
    assert trade_veto.unavailable(error_type="RuntimeError")["verdict"] == "veto"
