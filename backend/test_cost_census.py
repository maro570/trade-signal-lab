"""The cost census: the arithmetic that decides whether a cell is worth anything.

These tests hold the parts that can quietly lie: a trade that is scored as a win because the
target was reached after the stop, a cell priced on a single reading, a volatility bucket that
is really just the instrument, and a deflation that a degenerate series turns into nonsense.
"""
import math

import cost_census
import cost_probe


def _bars(count, *, start=100.0, step=0.0, spread=0.001, first_ts=1_700_000_000):
    """A straight line of hourly bars with a fixed high/low band around each close."""
    rows = []
    price = start
    for index in range(count):
        rows.append({"bar_ts": first_ts + index * 3600, "open": price, "high": price * (1 + spread),
                     "low": price * (1 - spread), "close": price})
        price *= (1 + step)
    return rows


def _store(tmp_path, bars, *, instrument="EURUSD", timeframe="1h", live=()):
    path = tmp_path / "feed.sqlite3"
    for bar in bars:
        cost_probe.record_bar(instrument, timeframe, bar_ts=bar["bar_ts"],
                              bar_open=bar["open"], bar_high=bar["high"],
                              bar_low=bar["low"], bar_close=bar["close"],
                              account_mode="demo", source="backfill", path=path)
    for index, (spread_pct, stop_pct) in enumerate(live):
        cost_probe.record(instrument, timeframe, spread_pct=spread_pct, stop_pct=stop_pct,
                          samples=3, sampled_at=bars[0]["bar_ts"] + index * 3600, path=path)
    return path


def test_a_target_reached_after_the_stop_is_a_stop():
    """The intrabar path is unknown, so the cheap assumption is the one that flatters least."""
    bars = _bars(40)
    bars[5].update({"high": bars[5]["close"] * 1.50, "low": bars[5]["close"] * 0.90})
    outcome = cost_census.path_outcome(bars, 4, 1.0, horizon_seconds=3600)
    assert outcome["long"] == cost_census.STOP
    assert outcome["short"] == cost_census.STOP


def test_the_stop_comes_before_the_target_when_it_is_hit_first():
    bars = _bars(40)
    bars[6]["low"] = bars[6]["close"] * 0.98      # stop first, at 2% against a 1% stop
    bars[7]["high"] = bars[7]["close"] * 1.10     # target afterwards, and it does not count
    outcome = cost_census.path_outcome(bars, 5, 1.0, horizon_seconds=3600)
    assert outcome["long"] == cost_census.STOP


def test_a_cell_with_one_reading_is_insufficient_not_cheap(tmp_path):
    """One measurement is not a median, and the census has to say so."""
    bars = _bars(120, step=0.0005)
    path = _store(tmp_path, bars, live=[(0.001, 1.0)])
    result = cost_census.census(path, levels=("slot",), horizon_days=1)
    slot = result["levels"]["slot"][0]
    assert slot["cost_samples"] == 1
    assert slot["cost_basis"] == "slot_thin"
    assert slot["pass"] is False


def test_volatility_buckets_are_relative_to_the_slot():
    reference = [1.0, 1.1, 1.2, 1.3, 1.4, 1.5]
    assert cost_census.vol_bucket(1.05, reference) == "low"
    assert cost_census.vol_bucket(1.25, reference) == "mid"
    assert cost_census.vol_bucket(1.45, reference) == "high"
    assert cost_census.vol_bucket(1.25, [1.0]) == "unknown"


def test_a_slot_that_costs_half_an_r_never_turns_positive(tmp_path):
    """The cost is subtracted from every trade, so a 0.5R slot cannot be a winner."""
    bars = _bars(200, step=0.0002, spread=0.0005)
    path = _store(tmp_path, bars, live=[(0.5, 1.0), (0.5, 1.0), (0.5, 1.0)])
    result = cost_census.census(path, levels=("slot",), horizon_days=1)
    slot = result["levels"]["slot"][0]
    assert slot["median_cost_r"] == 0.5
    assert slot["net_r_per_trade"] < 0


def test_a_degenerate_series_does_not_blow_up_the_deflation(tmp_path):
    """One series with no variance must not make every other deflation meaningless."""
    bars = _bars(200, step=0.0002)
    path = _store(tmp_path, bars, live=[(0.001, 1.0), (0.001, 1.0), (0.001, 1.0)])
    result = cost_census.census(path, levels=("cell",), horizon_days=1)
    for cell in result["levels"]["cell"]:
        if cell.get("deflated"):
            assert math.isfinite(cell["deflated"]["deflated_sharpe_probability"])
            assert cell["deflated"]["trial_sr_variance"] <= 4.0


def test_a_nearer_target_is_hit_more_often(tmp_path):
    """The sweep has to move the hit rate with the target, or it is not measuring the target."""
    bars = _bars(400, step=0.0001)
    path = _store(tmp_path, bars, live=[(0.001, 1.0), (0.001, 1.0), (0.001, 1.0)])
    sweep = cost_census.target_sweep(path, targets=(0.5, 2.0), horizons=(1,))
    near = [row for row in sweep["rows"] if row["target_r"] == 0.5]
    far = [row for row in sweep["rows"] if row["target_r"] == 2.0]
    assert near and far
    assert near[0]["target_rate"] >= far[0]["target_rate"]


def test_each_horizon_scores_its_own_entries(tmp_path):
    """A ten-day horizon must not be scored on the bars a ten-day window leaves over."""
    bars = _bars(400, step=0.0001)
    path = _store(tmp_path, bars, live=[(0.001, 1.0), (0.001, 1.0), (0.001, 1.0)])
    sweep = cost_census.target_sweep(path, targets=(1.0,), horizons=(1, 5))
    one = [row for row in sweep["rows"] if row["horizon_days"] == 1]
    five = [row for row in sweep["rows"] if row["horizon_days"] == 5]
    assert one and five
    assert one[0]["trades"] > five[0]["trades"]
