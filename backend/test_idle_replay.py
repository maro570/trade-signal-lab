"""Idle replay is bounded, and the scan wins every argument it has with it."""
import idle_replay


def setup_function():
    idle_replay.reset()


def test_nothing_runs_when_there_is_no_tradeable_slot():
    assert idle_replay.should_replay(tradeable_instruments=0, market_open=True) is True
    assert idle_replay.should_replay(tradeable_instruments=48, market_open=True) is False
    assert idle_replay.should_replay(tradeable_instruments=48, market_open=False) is True


def test_the_kill_switch_stops_it_entirely(monkeypatch):
    monkeypatch.setenv("TSL_IDLE_REPLAY_ENABLED", "0")
    assert idle_replay.enabled() is False
    report = idle_replay.run(["EURUSD"], lambda name: {"ok": name})
    assert report["stopped_reason"] == "disabled"
    assert report["ran"] == []


def test_the_instrument_list_is_capped_and_deduplicated():
    assert idle_replay.plan(["eurusd", "EURUSD", " gbpusd ", "", "usdjpy"], limit=2) == ["EURUSD", "GBPUSD"]


def test_an_empty_list_reports_no_instruments():
    report = idle_replay.run([], lambda name: {})
    assert report["stopped_reason"] == "no_instruments"
    assert report["ran"] == []


def test_low_headroom_stops_before_the_next_instrument():
    seen = []

    def evaluate(name):
        seen.append(name)
        return {"ok": name}

    headroom = iter([900, 100])       # fine for the first, refused for the second
    report = idle_replay.run(["EURUSD", "GBPUSD"], evaluate,
                             memory_probe=lambda: next(headroom), limit=2,
                             min_headroom_mb_floor=450)
    assert seen == ["EURUSD"]
    assert report["stopped_reason"] == "memory_low"
    assert report["skipped_instruments"] == ["GBPUSD"]
    assert report["headroom_mb"] == 100


def test_an_unreadable_memory_probe_refuses_rather_than_guesses():
    def broken():
        raise OSError("cgroup unreadable")
    report = idle_replay.run(["EURUSD"], lambda name: {"ok": name},
                             memory_probe=broken, min_headroom_mb_floor=450)
    assert report["ran"] == []
    assert report["stopped_reason"] == "memory_low"


def test_the_clock_budget_stops_the_pass():
    ticks = iter([0.0, 0.0, 40.0, 40.0])
    report = idle_replay.run(["EURUSD", "GBPUSD", "USDJPY"], lambda name: {"ok": name},
                             clock=lambda: next(ticks), max_seconds_budget=40.0, limit=3)
    assert [item["instrument"] for item in report["ran"]] == ["EURUSD"]
    assert report["stopped_reason"] == "budget"


def test_a_pass_that_overruns_switches_itself_off():
    ticks = iter([0.0, 0.0, 100.0])   # no instrument starts late, but the pass takes 100s
    report = idle_replay.run(["EURUSD"], lambda name: {"ok": name},
                             clock=lambda: next(ticks), max_seconds_budget=40.0)
    assert report["self_disabled"] is True
    assert report["stopped_reason"] == "overran_budget"
    assert idle_replay.enabled() is False
    assert idle_replay.status()["disabled_reason"] == "overran_budget"


def test_a_failing_replay_is_recorded_and_does_not_break_the_pass():
    def evaluate(name):
        if name == "EURUSD":
            raise RuntimeError("historical_requires_120_to_2000_candles")
        return {"ok": name}
    report = idle_replay.run(["EURUSD", "GBPUSD"], evaluate, limit=2,
                             max_seconds_budget=40.0, min_headroom_mb_floor=1,
                             memory_probe=lambda: 900)
    assert report["failed"]["EURUSD"].startswith("RuntimeError: historical_requires")
    assert [item["instrument"] for item in report["ran"]] == ["GBPUSD"]
