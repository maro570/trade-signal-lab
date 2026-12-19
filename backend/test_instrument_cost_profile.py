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
    assert row["reason"] == "realised_cost_per_r_above_ceiling"
    # The realised figure is what the decision uses; the median stays as a diagnostic.
    assert row["realised_cost_per_r"] == 32.0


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


def _pairs(monkeypatch, pruned):
    import main
    import instrument_cost_profile
    monkeypatch.setattr(instrument_cost_profile, "pruned_slots", lambda *a, **k: pruned)
    return main._apply_cost_profile([("EURUSD", "5m"), ("EURUSD", "1h"), ("PLNJPY", "5m")])


def test_the_sweep_drops_a_pruned_slot_and_keeps_the_frame_that_pays(monkeypatch):
    kept, pruned = _pairs(monkeypatch, {"EURUSD|5m": {
        "instrument": "EURUSD", "timeframe": "5m", "pruned_by": "feed",
        "feed": {"median_cost_per_r": 0.24}, "ledger": None}})
    # The same instrument stays on the hour: the frame is what was pruned, not the name.
    assert kept == [("EURUSD", "1h"), ("PLNJPY", "5m")]
    assert pruned["EURUSD|5m"]["pruned_by"] == "feed"


def test_an_unreadable_profile_prunes_nothing(monkeypatch):
    import main
    import instrument_cost_profile

    def _broken(*args, **kwargs):
        raise RuntimeError("ledger unavailable")

    monkeypatch.setattr(instrument_cost_profile, "pruned_slots", _broken)
    pairs = [("EURUSD", "5m"), ("PLNJPY", "5m")]
    kept, pruned = main._apply_cost_profile(pairs)
    assert kept == pairs and pruned == {}


def test_nothing_is_pruned_when_no_slot_has_earned_it(monkeypatch):
    kept, pruned = _pairs(monkeypatch, {})
    assert kept == [("EURUSD", "5m"), ("EURUSD", "1h"), ("PLNJPY", "5m")] and pruned == {}


# The feed measurement is the primary source; the ledger is the cross-check.
def _feed(tmp_path, instrument, cost_per_r, hours=(3, 9, 15)):
    import cost_probe
    path = tmp_path / "feed.sqlite3"
    for hour in hours:
        cost_probe.record(instrument, "5m", spread_pct=cost_per_r * 1.0, stop_pct=1.0,
                          samples=3, sampled_at=1_800_000_000 + hour * 3600, path=path)
    return path


def test_the_feed_prunes_on_measured_hours_not_on_candidate_rows(tmp_path, monkeypatch):
    import cost_probe
    feed_path = _feed(tmp_path, "PLNJPY", 32.0)
    monkeypatch.setattr(cost_probe, "_path", lambda: feed_path)
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path))
    row = instrument_cost_profile.feed_and_ledger(path=tmp_path / "ledger.sqlite3")["PLNJPY"]
    assert row["pruned"] is True and row["pruned_by"] == "feed"
    assert row["feed"]["session_hours"] == 3
    assert row["ledger"] is None


def test_one_session_hour_does_not_prune_however_wide(tmp_path, monkeypatch):
    import cost_probe
    feed_path = _feed(tmp_path, "PLNJPY", 32.0, hours=(9,))
    monkeypatch.setattr(cost_probe, "_path", lambda: feed_path)
    row = instrument_cost_profile.feed_and_ledger(path=tmp_path / "ledger.sqlite3")["PLNJPY"]
    assert row["pruned"] is False
    assert row["feed"]["enough_hours"] is False


def test_the_two_sources_are_compared_and_their_disagreement_is_reported(tmp_path, monkeypatch):
    import cost_probe
    feed_path = _feed(tmp_path, "EURUSD", 0.02)          # the feed says cheap
    monkeypatch.setattr(cost_probe, "_path", lambda: feed_path)
    ledger_path = tmp_path / "ledger.sqlite3"
    _enough(ledger_path, "EURUSD", 3.0)                  # the ledger says expensive
    row = instrument_cost_profile.feed_and_ledger(path=ledger_path)["EURUSD"]
    assert row["agreement"] == "disagree"
    assert row["pruned"] is True and row["pruned_by"] == "ledger"


def test_agreement_is_stated_when_both_sources_exist_and_agree(tmp_path, monkeypatch):
    import cost_probe
    feed_path = _feed(tmp_path, "EURUSD", 0.02)
    monkeypatch.setattr(cost_probe, "_path", lambda: feed_path)
    ledger_path = tmp_path / "ledger.sqlite3"
    _enough(ledger_path, "EURUSD", 0.02)
    row = instrument_cost_profile.feed_and_ledger(path=ledger_path)["EURUSD"]
    assert row["agreement"] == "agree" and row["pruned"] is False


# The slot is the pruning unit: the same instrument can pay on one frame and not another.
def test_a_slot_is_pruned_on_its_own_frame_numbers(tmp_path, monkeypatch):
    import cost_probe
    path = tmp_path / "feed.sqlite3"
    for hour in (3, 9, 15):
        cost_probe.record("EURUSD", "5m", spread_pct=0.30, stop_pct=1.0, samples=3,
                          sampled_at=1_800_000_000 + hour * 3600, path=path)
        cost_probe.record("EURUSD", "1h", spread_pct=0.05, stop_pct=1.0, samples=3,
                          sampled_at=1_800_000_000 + hour * 3600, path=path)
    monkeypatch.setattr(cost_probe, "_path", lambda: path)
    pruned = instrument_cost_profile.pruned_slots(path=tmp_path / "ledger.sqlite3")
    assert list(pruned) == ["EURUSD|5m"]
    assert pruned["EURUSD|5m"]["feed"]["median_cost_per_r"] == 0.3


def test_a_slot_with_too_few_session_hours_is_kept(tmp_path, monkeypatch):
    import cost_probe
    path = tmp_path / "feed.sqlite3"
    cost_probe.record("EURUSD", "5m", spread_pct=0.90, stop_pct=1.0, samples=3,
                      sampled_at=1_800_000_000, path=path)
    monkeypatch.setattr(cost_probe, "_path", lambda: path)
    assert instrument_cost_profile.pruned_slots(path=tmp_path / "ledger.sqlite3") == {}
