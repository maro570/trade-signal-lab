"""Tests for the news experiment harness: mechanics only, no network, no model."""
from __future__ import annotations

import datetime as dt
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import arms  # noqa: E402
import calendar_source  # noqa: E402
import rules  # noqa: E402
import stats  # noqa: E402


def bar(stamp, o, h, l, c):
    return {"timestamp": int(stamp.timestamp()), "start": stamp.isoformat() + "+00:00",
            "open": o, "high": h, "low": l, "close": c, "volume": 1.0}


def signal(index=9, direction="BUY", atr=0.0010):
    return rules.Signal(symbol="EURUSD", index=index, time_utc="2024-01-01T09:00:00+00:00",
                        direction=direction, atr=atr, score=4.0, regime="trend",
                        votes={"BUY": 4.0, "SELL": 0.0})


def test_target_hit_pays_target_ratio_minus_cost():
    start = dt.datetime(2024, 1, 1, 9)
    bars = [bar(start + dt.timedelta(hours=i), 1.1000, 1.1005, 1.0995, 1.1000) for i in range(10)]
    bars.append(bar(start + dt.timedelta(hours=10), 1.1000, 1.1002, 1.0998, 1.1001))   # entry bar
    bars.append(bar(start + dt.timedelta(hours=11), 1.1001, 1.1030, 1.1000, 1.1025))   # target
    trade = rules.simulate(signal(), bars, spread_price=0.0)
    assert trade.exit_reason == "target"
    assert trade.r == pytest.approx(4.0 / 3.0, abs=1e-6)


def test_stop_hit_costs_one_r_plus_spread():
    start = dt.datetime(2024, 1, 1, 9)
    bars = [bar(start + dt.timedelta(hours=i), 1.1000, 1.1005, 1.0995, 1.1000) for i in range(10)]
    bars.append(bar(start + dt.timedelta(hours=10), 1.1000, 1.1002, 1.0998, 1.1001))
    bars.append(bar(start + dt.timedelta(hours=11), 1.1001, 1.1002, 1.0950, 1.0960))
    trade = rules.simulate(signal(), bars, spread_price=0.0)
    assert trade.exit_reason == "stop"
    assert trade.r == pytest.approx(-1.0, abs=1e-6)


def test_bar_touching_stop_and_target_is_scored_as_the_stop():
    start = dt.datetime(2024, 1, 1, 9)
    bars = [bar(start + dt.timedelta(hours=i), 1.1000, 1.1005, 1.0995, 1.1000) for i in range(10)]
    bars.append(bar(start + dt.timedelta(hours=10), 1.1000, 1.1002, 1.0998, 1.1001))
    bars.append(bar(start + dt.timedelta(hours=11), 1.1001, 1.1030, 1.0950, 1.1000))
    trade = rules.simulate(signal(), bars, spread_price=0.0)
    assert trade.exit_reason == "stop"


def test_spread_reduces_r_by_its_share_of_risk():
    start = dt.datetime(2024, 1, 1, 9)
    bars = [bar(start + dt.timedelta(hours=i), 1.1000, 1.1005, 1.0995, 1.1000) for i in range(10)]
    bars.append(bar(start + dt.timedelta(hours=10), 1.1000, 1.1002, 1.0998, 1.1001))
    bars.append(bar(start + dt.timedelta(hours=11), 1.1001, 1.1030, 1.1000, 1.1025))
    free = rules.simulate(signal(), bars, spread_price=0.0)
    paid = rules.simulate(signal(), bars, spread_price=0.0003)   # 0.3 of the 1.5*0.001 risk
    assert free.r - paid.r == pytest.approx(0.0003 / 0.0015, abs=1e-6)


def test_blackout_window_is_inclusive_at_the_edges():
    event = {"time_utc": "2024-01-01T13:30:00Z", "currency": "USD", "title": "NFP"}
    inside = arms.in_blackout("2024-01-01T13:00:00+00:00", [event])
    edge_after = arms.in_blackout("2024-01-01T14:00:00+00:00", [event])
    outside = arms.in_blackout("2024-01-01T14:01:00+00:00", [event])
    assert inside is not None and edge_after is not None and outside is None


def test_only_events_of_the_pairs_currencies_apply():
    events = [{"time_utc": "2024-01-01T13:30:00Z", "currency": "JPY", "title": "BoJ"}]
    assert arms.in_blackout("2024-01-01T13:30:00+00:00", arms.events_for("EURUSD", events)) is None
    assert arms.in_blackout("2024-01-01T13:30:00+00:00", arms.events_for("USDJPY", events)) is not None


def test_calendar_filter_counts_every_drop():
    events = [
        {"time_utc": None, "importance": 1, "forecast": 1, "actual": 1},
        {"time_utc": "2024-01-01T00:00:00Z", "importance": 1, "forecast": None, "actual": 1},
        {"time_utc": "2024-01-01T00:00:00Z", "importance": 1, "forecast": 1, "actual": None},
        {"time_utc": "2024-01-01T00:00:00Z", "importance": 0, "forecast": 1, "actual": 1},
        {"time_utc": "2024-01-01T00:00:00Z", "importance": 1, "forecast": 1, "actual": 2},
    ]
    kept, audit = calendar_source.point_in_time(events)
    assert len(kept) == 1
    assert audit["dropped"] == {"no_time": 1, "no_forecast": 1, "no_actual": 1, "low_importance": 1}
    assert audit["exact_match_rate"] == 0.0


def test_bootstrap_of_an_arm_against_itself_is_zero():
    trades = [{"entry_time": f"2024-01-{day:02d}T10:00:00+00:00", "r": 0.5 if day % 2 else -1.0}
              for day in range(1, 15)]
    result = stats.cluster_bootstrap(trades, trades, resamples=500)
    assert result["diff"] == 0.0
    assert result["low"] == 0.0 and result["high"] == 0.0


def test_decision_requires_both_conditions():
    arm_stats = {"A": {"mean_r": -0.2}, "B": {"mean_r": -0.19}, "C": {"mean_r": -0.10}}
    good = {"diff": 0.10, "low": 0.01, "high": 0.2}
    weak = {"diff": 0.10, "low": -0.01, "high": 0.2}
    assert stats.decision(arm_stats, good, good)["verdict"] == "pass"
    assert stats.decision(arm_stats, good, weak)["verdict"] == "fail"
    assert stats.decision(arm_stats, weak, good)["verdict"] == "partial_model_beats_filter_but_not_rules"


def test_gap_through_stop_fills_at_the_open_not_the_stop():
    start = dt.datetime(2024, 1, 1, 9)
    bars = [bar(start + dt.timedelta(hours=i), 1.1000, 1.1005, 1.0995, 1.1000) for i in range(10)]
    bars.append(bar(start + dt.timedelta(hours=10), 1.1000, 1.1002, 1.0998, 1.1001))
    bars.append(bar(start + dt.timedelta(hours=11), 1.0950, 1.0955, 1.0940, 1.0945))   # opens below the stop
    trade = rules.simulate(signal(), bars, spread_price=0.0)
    assert trade.exit_reason == "gap_stop"
    assert trade.r < -1.0


def test_model_sees_only_releases_already_published():
    past = {"time_utc": "2024-01-01T13:30:00Z", "currency": "USD", "title": "NFP", "actual": 1, "forecast": 1}
    future = {"time_utc": "2024-01-01T15:00:00Z", "currency": "USD", "title": "CPI", "actual": 9, "forecast": 1}
    seen = arms.nearby_events("2024-01-01T14:00:00+00:00", [past, future])
    assert seen == [past]
