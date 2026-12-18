"""Real-book automatic execution and the per-account daily loss guard.

The owner approved automatic execution on his real Exness account on 2026-12-18, with a hard
daily loss guard at 20% of the account. This file pins the two halves that make that safe to
run: the guard's value per book, and the exact conditions under which the real book may place
a candidate with nobody approving it.
"""
import pytest

import main


def test_the_daily_guard_is_per_book_and_the_demo_ceiling_is_unchanged(monkeypatch):
    monkeypatch.delenv("LIVE_AUTO_MAX_DAILY_LOSS_PCT", raising=False)
    monkeypatch.delenv("LIVE_AUTO_MAX_DAILY_LOSS_PCT_REAL", raising=False)
    monkeypatch.delenv("LIVE_AUTO_MAX_DAILY_LOSS_PCT_DEMO", raising=False)
    assert main._live_daily_loss_limit("demo") == 2.0
    assert main._live_daily_loss_limit("real") == 20.0


def test_an_operator_can_tighten_a_book_but_never_loosen_it_past_its_ceiling(monkeypatch):
    monkeypatch.setenv("LIVE_AUTO_MAX_DAILY_LOSS_PCT_REAL", "35")
    assert main._live_daily_loss_limit("real") == 20.0
    monkeypatch.setenv("LIVE_AUTO_MAX_DAILY_LOSS_PCT_REAL", "5")
    assert main._live_daily_loss_limit("real") == 5.0
    monkeypatch.setenv("LIVE_AUTO_MAX_DAILY_LOSS_PCT_DEMO", "9")
    assert main._live_daily_loss_limit("demo") == 2.0


def test_the_legacy_single_knob_still_sets_only_the_demo_book(monkeypatch):
    monkeypatch.setenv("LIVE_AUTO_MAX_DAILY_LOSS_PCT", "1.5")
    monkeypatch.delenv("LIVE_AUTO_MAX_DAILY_LOSS_PCT_REAL", raising=False)
    assert main._live_daily_loss_limit("demo") == 1.5
    assert main._live_daily_loss_limit("real") == 20.0


def test_an_unknown_book_reads_as_real():
    assert main._live_daily_loss_limit("nonsense") == main._live_daily_loss_limit("real")


def test_a_malformed_limit_falls_back_to_the_books_default(monkeypatch):
    monkeypatch.setenv("LIVE_AUTO_MAX_DAILY_LOSS_PCT_REAL", "not-a-number")
    assert main._live_daily_loss_limit("real") == 20.0


def test_the_real_book_never_executes_unattended_by_default(monkeypatch):
    monkeypatch.delenv(main.REAL_AUTONOMOUS_SWITCH, raising=False)
    assert main._may_execute_without_human("real", {"require_trade_approval": "0"}) is False


def test_the_real_book_needs_both_the_switch_and_approval_off(monkeypatch):
    monkeypatch.setenv(main.REAL_AUTONOMOUS_SWITCH, "true")
    assert main._may_execute_without_human("real", {"require_trade_approval": "1"}) is False
    assert main._may_execute_without_human("real", {"require_trade_approval": "0"}) is True
    monkeypatch.setenv(main.REAL_AUTONOMOUS_SWITCH, "false")
    assert main._may_execute_without_human("real", {"require_trade_approval": "0"}) is False


def test_an_unknown_account_never_executes_unattended(monkeypatch):
    monkeypatch.setenv(main.REAL_AUTONOMOUS_SWITCH, "true")
    assert main._may_execute_without_human("", {"require_trade_approval": "0"}) is False
    assert main._may_execute_without_human("other", {"require_trade_approval": "0"}) is False


def test_the_demo_book_is_unaffected_by_the_real_switch(monkeypatch):
    monkeypatch.setenv(main.REAL_AUTONOMOUS_SWITCH, "false")
    monkeypatch.setenv("LIVE_AUTO_DEMO_AUTO_APPROVE", "true")
    assert main._may_execute_without_human("demo", {"require_trade_approval": "1"}) is True


def test_the_status_publishes_the_guard_it_would_use(monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("LIVE_TRADING_ENABLED", "false")
    monkeypatch.delenv("LIVE_AUTO_MAX_DAILY_LOSS_PCT_REAL", raising=False)
    monkeypatch.setenv(main.REAL_AUTONOMOUS_SWITCH, "true")
    data = TestClient(main.app).get("/exness/live/status").json()
    limits = data["limits"]
    assert limits["max_daily_loss_pct"] == 2.0
    assert limits["max_daily_loss_pct_by_account"] == {"demo": 2.0, "real": 20.0}
    assert limits["daily_loss_ceiling_pct_by_account"] == {"demo": 2.0, "real": 20.0}
    assert limits["real_autonomous_execution"] is True
    assert limits["real_autonomous_switch"] == "LIVE_AUTO_REAL_AUTONOMOUS"
