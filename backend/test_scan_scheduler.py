"""Spend the next cycle on the stalest frame, and never call a skip an evaluation."""
from datetime import datetime, timezone

import scan_scheduler

PAIRS = [("EURUSD", "1m"), ("GBPUSD", "1m"), ("EURUSD", "5m"), ("EURUSD", "1h"), ("XAUUSD", "1m")]


def _now(text="2026-12-17T12:00:00"):
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp()


def test_the_stalest_frame_relative_to_its_own_interval_wins():
    now = _now()
    # The 1m pair was last seen three minutes ago (ratio 3); the 1h pair ten minutes ago
    # (ratio 0.17). Even though the 1h pair is older in seconds, the 1m pair is staler.
    seen = {scan_scheduler.slot_key("EURUSD", "1m"): int(now) - 180,
            scan_scheduler.slot_key("EURUSD", "1h"): int(now) - 600,
            scan_scheduler.slot_key("GBPUSD", "1m"): int(now) - 60,
            scan_scheduler.slot_key("EURUSD", "5m"): int(now) - 300,
            scan_scheduler.slot_key("XAUUSD", "1m"): int(now) - 60}
    choice = scan_scheduler.next_slot(PAIRS, seen, now)
    assert choice["due"] is True
    assert (choice["instrument"], choice["timeframe"]) == ("EURUSD", "1m")
    assert choice["staleness_ratio"] == 3.0


def test_a_frame_whose_candle_has_not_closed_is_not_due():
    now = _now()
    seen = {scan_scheduler.slot_key("EURUSD", "1m"): int(now) - 10,
            scan_scheduler.slot_key("GBPUSD", "1m"): int(now) - 10,
            scan_scheduler.slot_key("EURUSD", "5m"): int(now) - 10,
            scan_scheduler.slot_key("EURUSD", "1h"): int(now) - 10,
            scan_scheduler.slot_key("XAUUSD", "1m"): int(now) - 10}
    assert scan_scheduler.next_slot(PAIRS, seen, now)["due"] is False


def test_a_never_evaluated_slot_is_ranked_first_but_bounded():
    now = _now()
    seen = {scan_scheduler.slot_key("EURUSD", "1m"): int(now) - 60}
    choice = scan_scheduler.next_slot([("EURUSD", "1m"), ("GBPUSD", "1m")], seen, now)
    assert choice["instrument"] == "GBPUSD"
    assert choice["staleness_ratio"] <= scan_scheduler.NEVER_EVALUATED_INTERVALS


def test_a_closed_instrument_does_not_consume_the_cycle():
    now = _now()
    seen = {scan_scheduler.slot_key("XAUUSD", "1m"): int(now) - 600,
            scan_scheduler.slot_key("EURUSD", "1m"): int(now) - 120,
            scan_scheduler.slot_key("GBPUSD", "1m"): int(now) - 30,
            scan_scheduler.slot_key("EURUSD", "5m"): int(now) - 60,
            scan_scheduler.slot_key("EURUSD", "1h"): int(now) - 60}
    choice = scan_scheduler.next_slot(PAIRS, seen, now, is_open=lambda name: name != "XAUUSD")
    assert choice["instrument"] == "EURUSD"
    assert choice["closed_skipped"] >= 1


def test_everything_closed_or_fresh_reports_no_slot():
    now = _now()
    choice = scan_scheduler.next_slot(PAIRS, {}, now, is_open=lambda name: False)
    assert choice["due"] is False
    assert choice["closed_skipped"] == len(PAIRS)


def test_the_report_says_which_frames_are_worse_than_their_own_interval():
    now = _now()
    seen = {scan_scheduler.slot_key("EURUSD", "1m"): int(now) - 900,     # 15 intervals: stale
            scan_scheduler.slot_key("GBPUSD", "1m"): int(now) - 60,
            scan_scheduler.slot_key("EURUSD", "5m"): int(now) - 300,     # one interval: fresh
            scan_scheduler.slot_key("EURUSD", "1h"): int(now) - 3600,
            scan_scheduler.slot_key("XAUUSD", "1m"): int(now) - 120}
    report = scan_scheduler.staleness_report(PAIRS, seen, now)
    assert report["1m"]["worse_than_interval"] is True
    assert report["1m"]["worst_instrument"] == "EURUSD"
    assert report["1m"]["worst_ratio"] == 15.0
    assert report["5m"]["fresh"] is True
    assert report["1h"]["fresh"] is True
    assert report["1m"]["slots"] == 3


def test_a_slot_with_no_vote_skips_the_ensemble_but_is_still_an_evaluation():
    report = {"direction": "WAIT", "strategy_signals": [
        {"strategy": "bollinger_rsi_mean_reversion", "direction": "WAIT"},
        {"strategy": "macd_roc_momentum", "direction": "WAIT"}]}
    decision = scan_scheduler.prefilter(report)
    assert decision["run_ensemble"] is False
    assert decision["reason"] == "strategy_direction_wait"
    assert decision["votes"] == 0


def test_a_vote_earns_the_full_ensemble():
    report = {"direction": "BUY",
              "strategy_signals": [{"strategy": "donchian_atr_breakout", "direction": "BUY"},
                                   {"strategy": "macd_roc_momentum", "direction": "WAIT"}]}
    decision = scan_scheduler.prefilter(report)
    assert decision["run_ensemble"] is True
    assert decision["votes"] == 1


def test_an_unreadable_report_fails_open_toward_the_ensemble():
    assert scan_scheduler.prefilter(None)["run_ensemble"] is True
    assert scan_scheduler.prefilter({})["run_ensemble"] is True
    # Signals present but no usable aggregate direction: not evidence of no signal.
    assert scan_scheduler.prefilter({"strategy_signals": []})["run_ensemble"] is True


def test_a_vote_under_the_score_floor_skips_the_ensemble_too():
    """Fusion needs the aggregate direction, so a weak vote cannot produce a candidate."""
    report = {"direction": "WAIT", "score": 0,
              "strategy_signals": [{"strategy": "macd_roc_momentum", "direction": "BUY"}]}
    decision = scan_scheduler.prefilter(report)
    assert decision["run_ensemble"] is False
    assert decision["votes"] == 1


def test_the_wait_sample_is_a_fixed_share_and_reproducible():
    keys = [(f"PAIR{index}", "5m", 1_700_000_000 + index * 300) for index in range(4000)]
    sampled = sum(1 for instrument, timeframe, ts in keys
                  if scan_scheduler.wait_sample_decision(instrument, timeframe, ts)["sample"])
    share = sampled / len(keys)
    assert 0.03 <= share <= 0.07, share          # 5% with room for hash noise
    # The same slot and candle decide the same way twice.
    first = scan_scheduler.wait_sample_decision("EURUSD", "5m", 1_700_000_000)
    second = scan_scheduler.wait_sample_decision("EURUSD", "5m", 1_700_000_000)
    assert first == second
    assert first["rate"] == scan_scheduler.WAIT_SAMPLE_RATE


def test_a_zero_rate_means_no_recording_pass():
    decision = scan_scheduler.wait_sample_decision("EURUSD", "5m", 1_700_000_000, rate=0.0)
    assert decision["sample"] is False
    assert decision["rate"] == 0.0
