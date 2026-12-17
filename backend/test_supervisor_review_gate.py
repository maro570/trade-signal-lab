"""The review spends quota the veto needs, so it only runs when there is something to supervise.

Three states per book, not two: a book that was never configured is absent and contributes
nothing, a configured book with a fresh check contributes its count, and anything else is
unknown. Unknown is supervised, because "we could not look" is not "there is nothing there".
An absent book is not unknown, because there is provably nothing to look at.
"""
import datetime as dt

import auto_live
import main
import position_manager


def _checked(seconds_ago: int = 30) -> str:
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=seconds_ago)).isoformat()


def _state(count=0, status="healthy", checked=30):
    return {"lifecycle_positions_count": str(count), "lifecycle_status": status,
            "lifecycle_last_check_at": _checked(checked)}


def _absent():
    return {"lifecycle_status": "not_configured", "lifecycle_positions_count": "0",
            "lifecycle_last_check_at": ""}


def _patch(monkeypatch, positions, states, configured=("demo", "real")):
    monkeypatch.setattr(position_manager, "open_positions", lambda *a, **k: positions)
    monkeypatch.setattr(auto_live, "get_state", lambda mode="demo": states.get(mode, {}))
    monkeypatch.setattr(main, "exness_profile_status",
                        lambda: {mode: {"configured": mode in configured} for mode in ("demo", "real")})


def test_a_configured_book_confirmed_empty_is_flat_and_skips(monkeypatch):
    _patch(monkeypatch, [], {"demo": _state(0), "real": _state(0)})
    assert main._book_state() == ("flat", "snapshot_confirmed_empty")
    assert main._supervisor_review_allowed(["groq"]) == (False, "flat_book_nothing_to_supervise")


def test_an_unconfigured_book_is_absent_and_does_not_make_the_state_unknown(monkeypatch):
    """The live case: the real profile is not configured, so no reconciliation ever writes
    not_configured and its state stays at the default not_checked. The profile decides."""
    unconfigured_default = {"lifecycle_status": "not_checked", "lifecycle_positions_count": "0",
                            "lifecycle_last_check_at": ""}
    _patch(monkeypatch, [], {"demo": _state(0), "real": unconfigured_default}, configured=("demo",))
    assert main._book_state() == ("flat", "snapshot_confirmed_empty")


def test_the_profile_is_what_decides_absence_not_the_lifecycle_status(monkeypatch):
    """A configured book whose state says not_configured is still a book that exists."""
    _patch(monkeypatch, [], {"demo": _state(0), "real": _absent()}, configured=("demo", "real"))
    assert main._book_state()[0] == "unknown"


def test_no_configured_book_at_all_is_flat(monkeypatch):
    _patch(monkeypatch, [], {"demo": _absent(), "real": _absent()}, configured=())
    assert main._book_state() == ("flat", "no_configured_book")
    assert main._supervisor_review_allowed(["groq"])[0] is False


def test_an_unconfigured_book_holding_a_counted_position_is_still_open(monkeypatch):
    """Absent profiles contribute nothing, but a position is a position."""
    _patch(monkeypatch, [], {"demo": _state(0), "real": _state(2)}, configured=("demo", "real"))
    assert main._book_state() == ("open", "real_lifecycle_count")


def test_a_degraded_book_is_unknown_and_is_supervised(monkeypatch):
    _patch(monkeypatch, [], {"demo": _state(0, "degraded", 10), "real": _absent()})
    state, why = main._book_state()
    assert state == "unknown"
    assert why.startswith("demo_lifecycle_degraded")
    allowed, reason = main._supervisor_review_allowed(["groq"])
    assert allowed is True and reason.startswith("unknown_book")


def test_a_stale_check_is_unknown_rather_than_flat(monkeypatch):
    _patch(monkeypatch, [],
           {"demo": _state(0, "healthy", main.LIFECYCLE_FRESH_SECONDS + 60), "real": _absent()})
    state, why = main._book_state()
    assert state == "unknown"
    assert "stale" in why


def test_an_unchecked_configured_book_is_unknown(monkeypatch):
    _patch(monkeypatch, [], {"demo": {}, "real": _absent()})
    assert main._book_state()[0] == "unknown"


def test_an_open_position_is_open_and_is_supervised(monkeypatch):
    _patch(monkeypatch, [{"position_id": "p1"}], {"demo": _absent(), "real": _absent()}, configured=())
    assert main._book_state() == ("open", "position_manager")
    assert main._supervisor_review_allowed(["groq"])[0] is True


def test_no_configured_provider_is_reported_as_that_rather_than_as_a_flat_book(monkeypatch):
    _patch(monkeypatch, [{"position_id": "p1"}], {"demo": _state(1), "real": _absent()})
    assert main._supervisor_review_allowed([]) == (False, "no_provider_configured")
