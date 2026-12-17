"""An instrument leaves the sweep on measured cost, and comes back the same way.

PLNJPY reached the ledger at 32.46 R and MXNJPY at 1.73 R: exotic crosses whose spread dwarfs
the stop. They are not a frame problem, and a hand-written list of bad instruments would go
stale, so the profile is measured from the ledger and recomputed every time.
"""
import candidate_shadow
import instrument_cost_profile


def _row(candidate_id, cost_per_r, instrument="PLNJPY", spread_pct=0.5):
    return {
        "candidate_id": candidate_id, "account_mode": "demo", "instrument": instrument,
        "timeframe": "5m", "direction": "BUY", "entry": "100.0", "stop_loss": "99.0",
        "take_profit": "101.33", "volume": "0.01", "notional": "100", "candle_timestamp": 1,
        "expires_at": 2, "_cost_per_r": cost_per_r, "_spread_pct": spread_pct,
    }


def _record(path, rows):
    """Record candidates whose own spread produces the cost per R we want to study."""
    for row in rows:
        # spread_pct chosen so cost_per_r = spread / 1.0 (entry 100, stop 99 -> 1% risk).
        candidate_shadow.record(
            {k: v for k, v in row.items() if not k.startswith("_")},
            created_at=1, cost={"spread_pct": row["_cost_per_r"], "basis": "tick"}, path=path)


def _enough(path, instrument, cost_per_r, count=instrument_cost_profile.MIN_SCORED_ROWS):
    _record(path, [_row(f"{instrument}-{index}", cost_per_r, instrument=instrument)
                   for index in range(count)])


def test_an_instrument_with_enough_wide_rows_is_pruned_with_its_numbers(tmp_path):
    path = tmp_path / "ledger.sqlite3"
    _enough(path, "PLNJPY", 32.0)
    row = instrument_cost_profile.profile(path=path)["PLNJPY"]
    assert row["pruned"] is True
    assert row["scored"] == instrument_cost_profile.MIN_SCORED_ROWS
    assert row["median_cost_per_r"] == 32.0
    assert row["reason"] == "median_cost_per_r_above_ceiling"


def test_a_handful_of_wide_rows_is_not_enough_to_prune(tmp_path):
    path = tmp_path / "ledger.sqlite3"
    _enough(path, "PLNJPY", 32.0, count=instrument_cost_profile.MIN_SCORED_ROWS - 1)
    row = instrument_cost_profile.profile(path=path)["PLNJPY"]
    assert row["pruned"] is False
    assert row["reason"] == "insufficient_rows"


def test_a_cheap_instrument_stays_whatever_the_row_count(tmp_path):
    path = tmp_path / "ledger.sqlite3"
    _enough(path, "EURUSD", 0.02, count=20)
    row = instrument_cost_profile.profile(path=path)["EURUSD"]
    assert row["pruned"] is False and row["reason"] == "within_ceiling"


def test_pruning_is_reversible_on_the_instruments_own_numbers(tmp_path):
    path = tmp_path / "ledger.sqlite3"
    _enough(path, "PLNJPY", 32.0)
    assert instrument_cost_profile.pruned_instruments(path=path).keys() == {"PLNJPY"}
    # The spread normalises: new rows land inside the ceiling and pull the median down.
    _record(path, [_row(f"later-{index}", 0.05) for index in range(20)])
    assert instrument_cost_profile.pruned_instruments(path=path) == {}
    assert instrument_cost_profile.profile(path=path)["PLNJPY"]["median_cost_per_r"] < 0.20


def test_an_unmeasured_instrument_is_never_pruned(tmp_path):
    path = tmp_path / "ledger.sqlite3"
    for index in range(12):
        candidate_shadow.record(_row(f"unmeasured-{index}", 0.0),
                                created_at=1, cost={"spread_pct": None, "basis": "unobserved"},
                                path=path)
    assert instrument_cost_profile.profile(path=path) == {}
    assert instrument_cost_profile.pruned_instruments(path=path) == {}


def test_the_profile_counts_only_scored_rows(tmp_path):
    path = tmp_path / "ledger.sqlite3"
    _enough(path, "PLNJPY", 32.0, count=5)
    for index in range(10):
        candidate_shadow.record(_row(f"unmeasured-{index}", 0.0), created_at=1,
                                cost={"spread_pct": None, "basis": "unobserved"}, path=path)
    row = instrument_cost_profile.profile(path=path)["PLNJPY"]
    assert row["scored"] == 5 and row["pruned"] is False


def _universe(monkeypatch, pruned):
    import main
    import instrument_cost_profile
    monkeypatch.setattr(instrument_cost_profile, "pruned_instruments", lambda *a, **k: pruned)
    return main._apply_cost_profile(["EURUSD", "PLNJPY", "MXNJPY"])


def test_the_sweep_drops_a_pruned_instrument_and_keeps_the_rest(monkeypatch):
    kept, pruned = _universe(monkeypatch, {"PLNJPY": {"scored": 8, "median_cost_per_r": 32.46}})
    assert kept == ["EURUSD", "MXNJPY"]
    assert pruned["PLNJPY"]["median_cost_per_r"] == 32.46


def test_an_unreadable_profile_prunes_nothing(monkeypatch):
    import main
    import instrument_cost_profile

    def _broken(*args, **kwargs):
        raise RuntimeError("ledger unavailable")

    monkeypatch.setattr(instrument_cost_profile, "pruned_instruments", _broken)
    kept, pruned = main._apply_cost_profile(["EURUSD", "PLNJPY"])
    assert kept == ["EURUSD", "PLNJPY"] and pruned == {}


def test_nothing_is_pruned_when_no_instrument_has_earned_it(monkeypatch):
    kept, pruned = _universe(monkeypatch, {})
    assert kept == ["EURUSD", "PLNJPY", "MXNJPY"] and pruned == {}
