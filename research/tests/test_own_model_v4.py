"""The bid/ask loader: spread from the two prices, and D1 against its own H1."""
import json
import math

from research import own_model_v4_data as data


def _bar(stamp, bid, ask, spread_pips=0.0001):
    return {"t": stamp, "bo": bid, "bh": bid + 0.0005, "bl": bid - 0.0005, "bc": bid,
            "ao": bid + spread_pips, "ah": bid + 0.0005 + spread_pips,
            "al": bid - 0.0005 + spread_pips, "ac": bid + spread_pips, "v": 1.0}


def test_spread_is_the_two_prices_and_its_size_in_basis_points():
    bars = [_bar(1_600_000_000, 1.1000, 1.1001)]
    series = data.spread_series(bars)
    assert series[0]["spread"] == pytest.approx(0.0001)
    assert series[0]["spread_bp"] == pytest.approx(0.0001 / 1.10005 * 10000)


def test_spread_by_hour_finds_the_cheapest_hour():
    import datetime

    start = 1_600_041_600  # a UTC midnight
    bars = []
    for hour in range(3):
        bars.append(_bar(start + hour * 3600, 1.1000, 1.1001, 0.0001 * (3 - hour)))
    table = data.spread_by_hour(bars)
    assert datetime.datetime.fromtimestamp(start, datetime.timezone.utc).hour == 0
    assert table["cheapest_hour_utc"] == 2
    assert table["by_hour"]["2"]["median_bp"] < table["by_hour"]["0"]["median_bp"]


def test_d1_against_h1_matches_when_the_daily_bar_is_the_hours_aggregated():
    hourly = []
    for index in range(6):
        bar = _bar(1_600_000_000 + index * 3600, 1.10 + index * 0.001, 1.10 + index * 0.0011)
        hourly.append(bar)
    daily = [{"t": 1_600_000_000, "bo": hourly[0]["bo"], "bh": max(b["bh"] for b in hourly),
              "bl": min(b["bl"] for b in hourly), "bc": hourly[-1]["bc"],
              "ao": hourly[0]["ao"], "ah": max(b["ah"] for b in hourly),
              "al": min(b["al"] for b in hourly), "ac": hourly[-1]["ac"], "v": 1.0}]
    check = data.d1_against_h1(daily, hourly)
    assert check["compared"] == 1
    assert check["mean_close_diff_bp"] == 0.0
    assert check["close_matches_within_1bp"] == 1.0


def test_a_daily_bar_that_is_not_its_hours_is_caught():
    hourly = [_bar(1_600_000_000 + index * 3600, 1.10, 1.1001) for index in range(4)]
    wrong = [{"t": 1_600_000_000, "bo": 1.10, "bh": 1.11, "bl": 1.09, "bc": 1.105,
              "ao": 1.1001, "ah": 1.1101, "al": 1.0901, "ac": 1.1051, "v": 1.0}]
    check = data.d1_against_h1(wrong, hourly)
    assert check["mean_close_diff_bp"] > 1.0
    assert check["close_matches_within_1bp"] == 0.0


import pytest  # noqa: E402  (kept last so the module-level helpers stay readable)
