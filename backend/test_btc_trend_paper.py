"""Tests for the BTCUSD trend paper journal. Stdlib only, no app imports."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import btc_trend_paper as module  # noqa: E402

DAY = 86400
START = 1609459200  # 2021-01-01 00:00 UTC, a Friday


def _bars(closes):
    return [(START + i * DAY, float(c)) for i, c in enumerate(closes)]


def _rising(n=400, rate=1.004):
    values, price = [], 100.0
    for _ in range(n):
        values.append(price)
        price *= rate
    return values


def _falling(n=400, rate=0.996):
    return _rising(n, rate)


def setup_function():
    os.environ["TSL_ACCOUNT_MODE"] = "demo"
    os.environ["TSL_BTC_TREND_PAPER"] = "1"
    os.environ["TSL_DATA_DIR"] = tempfile.mkdtemp(prefix="tsl-btc-trend-")


def test_signal_direction_and_warmup():
    rising, falling = _rising(), _falling()
    assert module.signal(rising) == module.LONG
    assert module.signal(falling) == module.SHORT
    assert module.signal(rising[:100]) == module.FLAT


def test_weekly_close_is_friday():
    assert module.is_weekly_close(START) is True          # Friday
    assert module.is_weekly_close(START + DAY) is False   # Saturday
    assert module.is_weekly_close(START + 3 * DAY) is False  # Monday


def test_tick_opens_once_and_is_idempotent():
    bars = _bars(_rising())
    first = module.tick(bars=bars, spread_pct=0.0136, spread_source="feed_measured",
                        swap_pct_per_day=0.01, swap_source="broker_spec")
    assert first["action"] in ("flip_0_to_1", "hold")
    again = module.tick(bars=bars, spread_pct=0.0136, spread_source="feed_measured",
                        swap_pct_per_day=0.01, swap_source="broker_spec")
    assert again["skipped"] == "already_read"
    report = module.summary()
    assert report["reads"] == 1


def test_flip_charges_both_spreads_and_accrues_swap():
    rising = _rising(400)
    module.tick(bars=_bars(rising), spread_pct=0.05, spread_source="feed_measured",
                swap_pct_per_day=0.01, swap_source="broker_spec")
    # Append a crash long enough to flip the 252-day average negative, ending on a Friday.
    crash = [rising[-1] * (0.90 ** k) for k in range(1, 300)]
    bars = _bars(rising + crash)
    while not module.is_weekly_close(bars[-1][0]):
        bars.pop()
    out = module.tick(bars=bars, spread_pct=0.05, spread_source="feed_measured",
                      swap_pct_per_day=0.01, swap_source="broker_spec")
    assert out["action"].startswith("flip_")
    report = module.summary()
    assert report["closed_trades"] >= 1
    assert report["spreads_measured"] >= 1
    assert report["swap_measured"] >= 1


def test_unmeasured_spread_is_not_assumed_zero():
    rising = _rising(400)
    module.tick(bars=_bars(rising), spread_pct=0.05, spread_source="feed_measured",
                swap_pct_per_day=0.01, swap_source="broker_spec")
    crash = [rising[-1] * (0.90 ** k) for k in range(1, 300)]
    bars = _bars(rising + crash)
    while not module.is_weekly_close(bars[-1][0]):
        bars.pop()
    module.tick(bars=bars, spread_pct=None, spread_source="unmeasured",
                swap_pct_per_day=None, swap_source="unmeasured")
    report = module.summary()
    assert report["trades_missing_a_cost"] >= 1
    assert report["net_pct_total"] is None or report["closed_trades"] > report["trades_missing_a_cost"]


def test_real_account_refuses():
    os.environ["TSL_ACCOUNT_MODE"] = "real"
    assert module.enabled() is False
    out = module.tick(bars=_bars(_rising()), spread_pct=0.05, spread_source="x",
                      swap_pct_per_day=0.01, swap_source="y")
    assert out["skipped"] == "disabled"


def test_a_pass_after_the_weekend_still_reads_fridays_close():
    """The host sleeps: a Sunday pass must record Friday's read, not skip the week."""
    bars = _bars(_rising())
    first = module.tick(bars=bars, spread_pct=0.01, spread_source="s", swap_pct_per_day=0.0,
                        swap_source="s")
    # Two more daily bars arrive (Saturday, Sunday) before the next pass.
    weekend = bars + [(bars[-1][0] + DAY, bars[-1][1]), (bars[-1][0] + 2 * DAY, bars[-1][1])]
    out = module.tick(bars=weekend, spread_pct=0.01, spread_source="s", swap_pct_per_day=0.0,
                      swap_source="s")
    assert out["skipped"] == "already_read"
    assert out["bar"] == first["bar"]


def test_not_enough_bars():
    out = module.tick(bars=_bars(_rising(50)), spread_pct=0.05, spread_source="x",
                      swap_pct_per_day=0.01, swap_source="y")
    assert out["skipped"] == "not_enough_bars"


def test_adapter_spread_from_cost_store():
    import sqlite3
    import btc_trend_paper_adapter as adapter
    db_path = Path(tempfile.mkdtemp()) / "cost.sqlite3"
    db = sqlite3.connect(db_path)
    db.execute("CREATE TABLE feed_cost_samples (instrument TEXT, timeframe TEXT, utc_hour INTEGER,"
               " cost_per_r REAL, spread_pct REAL, sampled_at INTEGER)")
    db.execute("INSERT INTO feed_cost_samples VALUES ('BTCUSD','5m',9,0.062,0.0136,?)",
               (START + 10 * DAY,))
    db.commit(); db.close()
    value, source = adapter.measured_spread("BTCUSD", db_path=db_path, now=START + 10 * DAY + 3600)
    assert abs(value - 0.0136) < 1e-9 and source.startswith("feed_cost_sample@")
    # a stale sample is refused rather than used
    stale, why = adapter.measured_spread("BTCUSD", db_path=db_path, now=START + 30 * DAY)
    assert stale is None and "stale" in why
    missing, why2 = adapter.measured_spread("ETHUSD", db_path=db_path, now=START + 10 * DAY)
    assert missing is None and why2 == "unmeasured:no_sample_for_instrument"


def test_adapter_swap_sign_and_missing():
    import btc_trend_paper_adapter as adapter
    rules = {"swap_long": -0.02, "swap_short": 0.005, "swap_multipliers": "0,0,1,0,0,0,3"}
    cost_long, source = adapter.swap_per_day_pct(rules, 1)
    assert abs(cost_long - 0.02) < 1e-12 and "swap_long" in source
    credit_short, _ = adapter.swap_per_day_pct(rules, -1)
    assert abs(credit_short + 0.005) < 1e-12
    none_value, why = adapter.swap_per_day_pct({}, 1)
    assert none_value is None and why == "unmeasured:no_swap_long"
