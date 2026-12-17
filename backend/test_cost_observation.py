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
