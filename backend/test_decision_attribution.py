"""Attribution for a combined decision: who moved it, and whose absence would change it."""
from __future__ import annotations

import pytest

from assembly import journal, meta as meta_engine


def _panel(*rows):
    return {"results": [{"engine_id": eid, "status": "running", "return_pct": move}
                        for eid, move in rows]}


def test_contributions_are_stored_with_the_decision(tmp_path):
    meta = meta_engine.combine(_panel(("a", 0.5), ("b", 0.45)), skill=None)
    journal.record_meta("dec_1", "EURUSD", "1h", meta, target=tmp_path / "j.sqlite3")
    stored = journal.meta_for("dec_1", target=tmp_path / "j.sqlite3")
    assert stored is not None
    contributions = stored["payload"]["contributions"]
    assert {c["engine_id"] for c in contributions} == {"a", "b"}
    assert abs(sum(c["weight"] for c in contributions) - 1.0) < 1e-9


def test_an_unknown_decision_is_not_invented(tmp_path):
    assert journal.meta_for("dec_missing", target=tmp_path / "j.sqlite3") is None


def test_leave_one_out_reports_the_engine_that_would_change_the_call():
    # Two engines agree and one mildly disagrees, so the call is BUY. Dropping the strongest
    # engine leaves a disagreement wide enough to turn the call into WAIT; dropping the mild
    # dissenter leaves the call intact. That is the distinction largest_influence cannot make.
    meta = meta_engine.combine(_panel(("a", 0.60), ("b", 0.59), ("c", -0.05)), skill=None)
    assert meta["direction"] == "BUY"
    rows = {row["engine_id"]: row for row in meta_engine.attribution(meta)}
    assert rows["a"]["would_change_call"] is True
    assert rows["a"]["direction"] == "WAIT"
    assert rows["c"]["would_change_call"] is False


def test_leave_one_out_keeps_the_call_when_the_rest_still_agrees():
    meta = meta_engine.combine(_panel(("a", 0.60), ("b", 0.50), ("c", 0.40)), skill=None)
    assert meta["direction"] == "BUY"
    rows = meta_engine.attribution(meta)
    assert all(row["would_change_call"] is False for row in rows)


def test_leave_one_out_is_the_same_rule_as_the_decision():
    """If the two rules diverged, "would it have changed the call" would describe another decision."""
    contributions = [{"engine_id": "a", "weight": 0.5, "return_pct": 0.4},
                     {"engine_id": "b", "weight": 0.5, "return_pct": -0.1}]
    outcome = meta_engine.decide(contributions)
    meta = meta_engine.combine(_panel(("a", 0.4), ("b", -0.1)), skill=None)
    assert outcome["direction"] == meta["direction"]
    assert abs(outcome["expected_return_pct"] - meta["expected_return_pct"]) < 1e-9


def test_a_single_engine_has_no_leave_one_out():
    meta = meta_engine.combine(_panel(("a", 0.5)), skill=None)
    assert meta_engine.attribution(meta) == []


def test_the_route_serves_contributions_and_the_leave_one_out(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import main

    # The route resolves the journal path per call, so pointing the override at the test file is
    # what makes the endpoint read what this test wrote.
    monkeypatch.setenv("TSL_SYSTEM_JOURNAL_PATH", str(tmp_path / "journal.sqlite3"))
    meta = meta_engine.combine(_panel(("a", 0.60), ("b", 0.59), ("c", -0.05)), skill=None)
    journal.record_meta("dec_route", "EURUSD", "1h", meta, target=tmp_path / "journal.sqlite3")
    response = TestClient(main.app).get("/system/decision/dec_route")
    body = response.json()
    assert response.status_code == 200
    assert body["found"] is True
    assert len(body["contributions"]) == 3
    assert any(row["would_change_call"] for row in body["leave_one_out"])
    assert TestClient(main.app).get("/system/decision/nope").json()["found"] is False
