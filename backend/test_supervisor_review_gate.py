"""The review spends quota the veto needs, so it only runs when there is something to supervise.

And "something to supervise" is a tri-state, not a boolean. A snapshot that fails leaves the
last good position count in place, so a stale zero and a confirmed empty book look identical
unless the gate asks how the number was obtained and when.
"""
import datetime as dt

import auto_live
import main
import position_manager


def _checked(seconds_ago: int = 30) -> str:
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=seconds_ago)).isoformat()


def _patch(monkeypatch, positions, states):
    monkeypatch.setattr(position_manager, "open_positions", lambda *a, **k: positions)
    monkeypatch.setattr(auto_live, "get_state", lambda mode="demo": states.get(mode, {}))


def _state(count=0, status="healthy", checked=30):
    return {"lifecycle_positions_count": str(count), "lifecycle_status": status,
            "lifecycle_last_check_at": _checked(checked)}


def test_a_confirmed_empty_book_is_flat_and_skips(monkeypatch):
    _patch(monkeypatch, [], {"demo": _state(0, "healthy", 30), "real": _state(0, "healthy", 30)})
    assert main._book_state() == ("flat", "snapshot_confirmed_empty")
    allowed, why = main._supervisor_review_allowed(["groq", "gemini"])
    assert allowed is False
    assert why == "flat_book_nothing_to_supervise"


def test_a_degraded_reconciliation_is_unknown_and_is_supervised(monkeypatch):
    """The fail-open: the count stays at its last value when the snapshot fails, so a stale
    zero would have read as flat and skipped the review on the cycle that mattered."""
    _patch(monkeypatch, [], {"demo": _state(0, "degraded", 10), "real": _state(0, "healthy", 10)})
    state, why = main._book_state()
    assert state == "unknown"
    assert why.startswith("demo_lifecycle_degraded")
    allowed, reason = main._supervisor_review_allowed(["groq"])
    assert allowed is True
    assert reason.startswith("unknown_book")


def test_a_stale_check_is_unknown_rather_than_flat(monkeypatch):
    _patch(monkeypatch, [],
           {"demo": _state(0, "healthy", main.LIFECYCLE_FRESH_SECONDS + 60), "real": _state(0, "healthy", 5)})
    state, why = main._book_state()
    assert state == "unknown"
    assert "stale" in why


def test_an_unchecked_book_is_unknown(monkeypatch):
    _patch(monkeypatch, [], {"demo": {}, "real": {}})
    assert main._book_state()[0] == "unknown"


def test_an_open_position_is_open_and_is_supervised(monkeypatch):
    _patch(monkeypatch, [{"position_id": "p1"}], {"demo": _state(0), "real": _state(0)})
    assert main._book_state() == ("open", "position_manager")
    assert main._supervisor_review_allowed(["groq"])[0] is True


def test_a_counted_position_without_a_manager_row_is_still_open(monkeypatch):
    _patch(monkeypatch, [], {"demo": _state(1), "real": _state(0)})
    assert main._book_state() == ("open", "demo_lifecycle_count")


def test_no_configured_provider_is_reported_as_that_rather_than_as_a_flat_book(monkeypatch):
    _patch(monkeypatch, [{"position_id": "p1"}], {"demo": _state(1), "real": _state(0)})
    assert main._supervisor_review_allowed([]) == (False, "no_provider_configured")
