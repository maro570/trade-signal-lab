"""The entry gate refuses every order while the lifecycle is not healthy.

This property is what lets the lifecycle reconciliation retry a blinking broker, and halt
only after a run of failures: while the check is failing, or being retried, or has just been
marked degraded, no candidate can reach the broker. If this test fails, none of that is safe.
"""
import auto_live
import main


def _armed_demo(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    auto_live.select_account("demo")
    auto_live.set_state(armed="1", account_mode="demo", lifecycle_status="healthy",
                        lifecycle_last_check_at="2026-12-19T10:00:00+00:00")
    monkeypatch.setattr(main, "_auto_live_flags", lambda mode: None)
    return {"account_mode": "demo", "instrument": "EURUSD", "timeframe": "5m",
            "candle_timestamp": 0}


def test_an_unhealthy_lifecycle_refuses_the_entry(tmp_path, monkeypatch):
    candidate = _armed_demo(tmp_path, monkeypatch)
    auto_live.set_state(lifecycle_status="degraded",
                        lifecycle_last_error="ExnessAPIError:upstream HTTP 503")
    import pytest
    with pytest.raises(ValueError, match="automatic_execution_requires_healthy_selected_account_lifecycle"):
        main._auto_live_execute_candidate(candidate)


def test_the_gate_stays_shut_across_the_retry_window(tmp_path, monkeypatch):
    candidate = _armed_demo(tmp_path, monkeypatch)
    import pytest

    class FailingClient:
        @classmethod
        def from_profile(cls, mode):
            return cls()
        def read_snapshot(self):
            raise RuntimeError("Exness upstream HTTP 503")

    monkeypatch.setattr(main, "ExnessReadOnlyClient", FailingClient)
    monkeypatch.setattr(main, "unresolved_requests", lambda limit=200: [])
    main._LIFECYCLE_FAILURES["demo"] = 0
    for attempt in range(main.LIFECYCLE_HALT_AFTER):
        with pytest.raises(Exception):
            main._reconcile_live_lifecycle("demo", True, True)
        # Every attempt inside the window: still armed or not, the gate is shut.
        with pytest.raises(ValueError, match="automatic_execution_requires_healthy_selected_account_lifecycle"):
            main._auto_live_execute_candidate(candidate)
    state = auto_live.get_state("demo")
    assert state["lifecycle_status"] == "degraded"
    assert state["armed"] == "0", "a run of failed checks is what halts the book"


def test_one_failed_check_does_not_halt_an_armed_book(tmp_path, monkeypatch):
    _armed_demo(tmp_path, monkeypatch)
    import pytest

    class FailingClient:
        @classmethod
        def from_profile(cls, mode):
            return cls()
        def read_snapshot(self):
            raise RuntimeError("Exness upstream HTTP 503")

    monkeypatch.setattr(main, "ExnessReadOnlyClient", FailingClient)
    monkeypatch.setattr(main, "unresolved_requests", lambda limit=200: [])
    main._LIFECYCLE_FAILURES["demo"] = 0
    with pytest.raises(Exception):
        main._reconcile_live_lifecycle("demo", True, True)
    state = auto_live.get_state("demo")
    assert state["armed"] == "1", "one blink is not a reason to stop the book"
    assert state["lifecycle_status"] == "degraded"


def test_a_healthy_check_resets_the_run(tmp_path, monkeypatch):
    _armed_demo(tmp_path, monkeypatch)
    main._LIFECYCLE_FAILURES["demo"] = 2
    monkeypatch.setattr(main, "unresolved_requests", lambda limit=200: [])

    class GoodClient:
        @classmethod
        def from_profile(cls, mode):
            return cls()
        def read_snapshot(self):
            return {"orders": [], "positions": []}

    monkeypatch.setattr(main, "ExnessReadOnlyClient", GoodClient)
    result = main._reconcile_live_lifecycle("demo", True, True)
    assert result["status"] == "healthy"
    assert main._LIFECYCLE_FAILURES["demo"] == 0
