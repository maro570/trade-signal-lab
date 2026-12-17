"""The review spends quota the veto needs, so it only runs when there is something to supervise."""
import auto_live
import main
import position_manager


def _patch(monkeypatch, positions, counts):
    monkeypatch.setattr(position_manager, "open_positions", lambda *a, **k: positions)
    monkeypatch.setattr(auto_live, "get_state",
                        lambda mode="demo": {"lifecycle_positions_count": str(counts.get(mode, 0))})


def test_a_flat_book_does_not_spend_provider_quota_on_a_review(monkeypatch):
    _patch(monkeypatch, [], {"demo": 0, "real": 0})
    allowed, why = main._supervisor_review_allowed(["groq", "gemini"])
    assert allowed is False
    assert why == "flat_book_nothing_to_supervise"


def test_an_open_position_lets_the_review_run(monkeypatch):
    _patch(monkeypatch, [{"position_id": "p1"}], {"demo": 1, "real": 0})
    assert main._supervisor_review_allowed(["groq"]) == (True, "open_position")


def test_a_position_the_broker_holds_but_the_manager_has_not_registered_still_counts(monkeypatch):
    _patch(monkeypatch, [], {"demo": 0, "real": 1})
    assert main._book_has_open_position() is True


def test_no_configured_provider_is_reported_as_that_rather_than_as_a_flat_book(monkeypatch):
    _patch(monkeypatch, [{"position_id": "p1"}], {"demo": 1, "real": 0})
    assert main._supervisor_review_allowed([]) == (False, "no_provider_configured")
