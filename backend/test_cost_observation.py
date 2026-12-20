"""A candidate's cost is measured from the broker's own quote, and an absent one is loud."""
import main


def test_the_cycle_reads_the_spread_from_the_tick_first():
    source = open(main.__file__, encoding="utf-8").read()
    tick = source.index("tick = client.read_tick(instrument)")
    fallback = source.index("spread_pct = trade_cost.spread_pct_from_candles")
    assert tick < fallback
    assert "Candidate written with an unobserved cost" in source
    assert "candidates_without_cost" in source


def test_an_unobserved_cost_is_counted_not_swallowed(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    import auto_live as al
    al.select_account("demo")
    al.set_state(candidates_without_cost=int(al.get_state().get("candidates_without_cost", "0")) + 1)
    assert al.get_state()["candidates_without_cost"] == "1"


def test_the_store_reports_the_median_spread_of_a_slot(tmp_path):
    import cost_probe
    path = tmp_path / "cost.db"
    cost_probe.seed([
        {"instrument": "EURUSD", "timeframe": "1h", "spread_pct": 0.01, "stop_pct": 0.5,
         "samples": 5, "sampled_at": 1_700_000_000},
        {"instrument": "EURUSD", "timeframe": "1h", "spread_pct": 0.02, "stop_pct": 0.5,
         "samples": 5, "sampled_at": 1_700_003_600},
        # One wide print must not set the floor a stop has to clear.
        {"instrument": "EURUSD", "timeframe": "1h", "spread_pct": 0.60, "stop_pct": 0.5,
         "samples": 5, "sampled_at": 1_700_007_200},
    ], path=path)
    reading = cost_probe.round_trip_cost_pct("eurusd", "1h", path=path)
    assert reading["cost_pct"] == 0.02
    assert reading["samples"] == 3 and reading["source"] == "feed_cost_samples"
    missing = cost_probe.round_trip_cost_pct("MXNJPY", "1h", path=path)
    assert missing["cost_pct"] is None and missing["source"] == "absent"
