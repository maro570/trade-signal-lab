"""The skill gate: does any engine beat a forecast that never moves?

The merged engine always answers with a direction. These tests pin down the one thing that was
missing before it: a per-engine verdict against the driftless baseline, with the sample count
and the significance rule that stop twenty lucky forecasts from reading as skill - and the
shadow/enforce split that keeps the demo trading while the evidence is collected.
"""
from __future__ import annotations

import pytest

from assembly import journal, meta, skill_gate


def _rows(engine_id: str, pairs: list[tuple[float, float]]) -> list[dict]:
    return [{"engine_id": engine_id, "predicted_return_pct": predicted,
             "realized_return_pct": realized} for predicted, realized in pairs]


def _panel(runs: list[dict]) -> dict:
    return {"results": runs}


def _run(engine_id: str, move: float) -> dict:
    return {"engine_id": engine_id, "status": "running", "return_pct": move,
            "last_close": 100.0, "forecast_close": [100.0 * (1 + move / 100)]}


def test_an_empty_table_refuses_to_claim_skill():
    out = skill_gate.evaluate([])
    assert out["verdict"] == "no_engine_beats_baseline"
    assert out["engines"] == {}
    assert out["beating"] == []
    assert out["samples_used"] == 0


def test_a_perfect_engine_beats_the_baseline():
    # Every forecast lands exactly on the realized move while the realized move is not zero,
    # so the baseline (which always says "no move") is wrong every time and the engine is not.
    pairs = [(1.0 if index % 2 else -1.0, 1.0 if index % 2 else -1.0) for index in range(24)]
    out = skill_gate.evaluate(_rows("perfect", pairs))
    row = out["engines"]["perfect"]
    assert row["samples"] == 24
    assert row["mae"] == 0
    assert row["baseline_mae"] == pytest.approx(1.0)
    assert row["skill"] == pytest.approx(1.0)
    assert row["zero_dispersion"] is True
    assert row["verdict"] == "beats_baseline"
    assert out["verdict"] == "engine_skill_established"
    assert out["beating"] == ["perfect"]


def test_an_engine_that_always_says_no_move_is_the_baseline():
    pairs = [(0.0, 1.0 if index % 2 else -1.0) for index in range(30)]
    out = skill_gate.evaluate(_rows("flat", pairs))
    row = out["engines"]["flat"]
    assert row["mae"] == pytest.approx(row["baseline_mae"])
    assert row["skill"] == pytest.approx(0.0)
    assert row["verdict"] == "no_better_than_baseline"
    assert out["verdict"] == "no_engine_beats_baseline"


def test_an_engine_worse_than_no_move_gets_a_negative_skill():
    pairs = [(-1.0 if index % 2 else 1.0, 1.0 if index % 2 else -1.0) for index in range(24)]
    out = skill_gate.evaluate(_rows("contrarian", pairs))
    row = out["engines"]["contrarian"]
    assert row["skill"] == pytest.approx(-1.0)
    assert row["verdict"] == "no_better_than_baseline"


def test_too_few_resolved_forecasts_is_unmeasured_not_skill():
    pairs = [(1.0, 1.0) for _ in range(skill_gate.MIN_SAMPLES - 1)]
    out = skill_gate.evaluate(_rows("young", pairs))
    assert out["engines"]["young"]["verdict"] == "unmeasured"
    assert out["unmeasured"] == ["young"]
    assert out["measured"] == []
    assert out["verdict"] == "no_engine_beats_baseline"


def test_a_lucky_average_is_not_skill():
    # The engine is better on average but wildly inconsistent: mean edge 0.1 with a spread of
    # 0.9, so the paired t-statistic is nowhere near 2. Skill alone would have passed it.
    pairs = [(1.0, 1.0) if index % 2 else (-0.8, 1.0) for index in range(26)]
    out = skill_gate.evaluate(_rows("lucky", pairs))
    row = out["engines"]["lucky"]
    assert row["skill"] == pytest.approx(0.1, abs=1e-6)
    assert row["t_stat"] is not None and row["t_stat"] < skill_gate.MIN_T_STAT
    assert row["verdict"] == "no_better_than_baseline"


def test_rows_without_a_resolved_number_are_ignored_not_zeroed():
    rows = _rows("a", [(1.0, 1.0)] * 24) + [
        {"engine_id": "a", "predicted_return_pct": 1.0, "realized_return_pct": None},
        {"engine_id": "", "predicted_return_pct": 1.0, "realized_return_pct": 1.0},
        {"engine_id": "a", "predicted_return_pct": float("nan"), "realized_return_pct": 1.0},
    ]
    out = skill_gate.evaluate(rows)
    assert out["engines"]["a"]["samples"] == 24
    assert out["ignored_rows"] == 3


def test_enforce_is_off_unless_the_environment_says_otherwise():
    assert skill_gate.enforce_requested({}) is False
    assert skill_gate.enforce_requested({"TSL_SKILL_GATE_ENFORCE": "0"}) is False
    assert skill_gate.enforce_requested({"TSL_SKILL_GATE_ENFORCE": "true"}) is True
    assert skill_gate.enforce_requested({"TSL_SKILL_GATE_ENFORCE": "1"}) is True


def _no_skill_gate() -> dict:
    return skill_gate.evaluate(_rows("a", [(0.0, 1.0)] * 30))


def _skill_gate_for(engine_id: str) -> dict:
    return skill_gate.evaluate(_rows(engine_id, [(1.0, 1.0)] * 24))


def test_shadow_records_the_gate_and_keeps_the_direction():
    out = meta.combine(_panel([_run("a", 0.4)]), gate=_no_skill_gate(), enforce=False)
    assert out["direction"] == "BUY"
    assert out["skill_gate"]["enforced"] is False
    assert out["skill_gate"]["verdict"] == "no_engine_beats_baseline"
    assert out["skill_gate"]["would_be_direction"] == "WAIT"
    assert out["skill_gate"]["engines"]["a"]["verdict"] == "no_better_than_baseline"


def test_enforced_gate_refuses_a_direction_when_nothing_beats_the_baseline():
    out = meta.combine(_panel([_run("a", 0.4)]), gate=_no_skill_gate(), enforce=True)
    assert out["direction"] == "WAIT"
    assert out["reason"] == "no_engine_beats_driftless_baseline"
    assert out["skill_gate"]["enforced"] is True
    # The number the engines would have produced is still recorded beside the refusal.
    assert out["expected_return_pct"] == pytest.approx(0.4)


def test_enforced_gate_keeps_only_the_engine_that_beat_the_baseline():
    out = meta.combine(_panel([_run("good", 0.4), _run("decoration", 0.4)]),
                       gate=_skill_gate_for("good"), enforce=True)
    assert out["engines_used"] == ["good"]
    assert out["direction"] == "BUY"
    dropped = {row["engine_id"]: row["reason"] for row in out["dropped"]}
    assert "skill_gate" in dropped["decoration"]


def test_enforced_gate_with_nothing_left_to_speak_stays_flat():
    out = meta.combine(_panel([_run("decoration", 0.4)]),
                       gate=_skill_gate_for("good"), enforce=True)
    assert out["available"] is False
    assert out["direction"] == "WAIT"
    assert out["reason"] == "no_engine_beats_driftless_baseline"
    assert out["dropped"][0]["engine_id"] == "decoration"


def test_no_gate_means_the_old_behaviour_unchanged():
    out = meta.combine(_panel([_run("a", 0.4)]))
    assert out["direction"] == "BUY"
    assert "skill_gate" not in out


def test_resolved_forecasts_round_trip_from_the_journal(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path))
    journal.record_forecasts("dec1", "EURUSD", "1h", [_run("a", 0.5), _run("b", -0.5)],
                             bar_timestamp=1_000)
    assert journal.resolved_pairs("EURUSD", "1h") == []
    journal.resolve_forecasts("EURUSD", "1h", 100.5, bar_timestamp=2_000)
    pairs = journal.resolved_pairs("EURUSD", "1h")
    assert len(pairs) == 2
    assert {row["engine_id"] for row in pairs} == {"a", "b"}
    for row in pairs:
        assert row["realized_return_pct"] == pytest.approx(0.5)
    gate = skill_gate.evaluate(pairs)
    assert set(gate["engines"]) == {"a", "b"}
    assert gate["engines"]["a"]["mae"] == 0
    assert gate["engines"]["b"]["mae"] == pytest.approx(1.0)


def test_a_forecast_is_not_resolved_against_the_bar_it_was_made_on(tmp_path, monkeypatch):
    """The defect this fix exists for: same-bar resolution recorded a realized return of 0."""
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path))
    journal.record_forecasts("dec1", "EURUSD", "1h", [_run("a", 0.5)], bar_timestamp=1_000)
    same_bar = journal.resolve_forecasts("EURUSD", "1h", 100.0, bar_timestamp=1_000)
    assert same_bar["resolved"] == 0
    assert same_bar["reason"] == "no_forecast_on_a_closed_bar"
    assert journal.resolved_pairs("EURUSD", "1h") == []
    later = journal.resolve_forecasts("EURUSD", "1h", 101.0, bar_timestamp=2_000)
    assert later["resolved"] == 1
    pairs = journal.resolved_pairs("EURUSD", "1h")
    assert pairs[0]["realized_return_pct"] == pytest.approx(1.0)


def test_a_forecast_with_no_bar_is_left_unresolved_rather_than_guessed(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path))
    journal.record_forecasts("dec1", "EURUSD", "1h", [_run("a", 0.5)])
    out = journal.resolve_forecasts("EURUSD", "1h", 101.0, bar_timestamp=9_000)
    assert out["resolved"] == 0
    assert journal.resolved_pairs("EURUSD", "1h") == []


def test_resolving_without_a_bar_timestamp_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path))
    journal.record_forecasts("dec1", "EURUSD", "1h", [_run("a", 0.5)], bar_timestamp=1_000)
    out = journal.resolve_forecasts("EURUSD", "1h", 101.0)
    assert out["resolved"] == 0
    assert out["reason"] == "bar_timestamp_required"


def test_the_last_decision_carries_its_gate_table(tmp_path, monkeypatch):
    """The per-engine table has to survive into what the screen reads, not only into a file."""
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path))
    combined = meta.combine(_panel([_run("a", 0.4)]), gate=_no_skill_gate(), enforce=False)
    journal.record_meta("dec1", "EURUSD", "1h", combined)
    last = journal.last_meta()
    assert last is not None
    assert last["direction"] == "BUY"
    assert last["skill_gate"]["verdict"] == "no_engine_beats_baseline"
    assert last["skill_gate"]["engines"]["a"]["samples"] == 30
