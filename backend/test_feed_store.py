"""The feed store: the shape it is in, the rows it keeps, and what it lets go of.

The store already existed as a spread-only hourly sample. These tests hold the migration that
carries those rows forward unchanged, the identity that stops a bar being written twice, and
the retention that drops reconstructible history without dropping a measurement.
"""
import sqlite3

import cost_probe


def _v1_store(path):
    """The store as it was before the recorder: spread only, no bar, everything NOT NULL."""
    db = sqlite3.connect(path)
    db.execute("""CREATE TABLE feed_cost_samples (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        instrument TEXT NOT NULL,
        timeframe TEXT NOT NULL,
        sampled_at INTEGER NOT NULL,
        utc_hour INTEGER NOT NULL,
        spread_pct REAL NOT NULL,
        samples INTEGER NOT NULL,
        stop_pct REAL NOT NULL,
        cost_per_r REAL NOT NULL
    )""")
    db.execute("INSERT INTO feed_cost_samples (instrument, timeframe, sampled_at, utc_hour,"
               " spread_pct, samples, stop_pct, cost_per_r) VALUES"
               " ('EURUSD','5m',1800000000,12,0.30,3,1.0,0.30)")
    db.commit()
    db.close()


def test_the_existing_rows_survive_the_migration(tmp_path):
    path = tmp_path / "feed.sqlite3"
    _v1_store(path)
    status = cost_probe.feed_status(path=path)
    assert status["rows"] == 1
    assert status["measured"] == 1
    assert status["bars"] == 0                 # the old row is a sample, not a bar
    assert status["by_account"]["unknown"]["rows"] == 1
    assert cost_probe.feed_profile(path=path)["EURUSD"]["median_cost_per_r"] == 0.30
    columns = {row[1] for row in sqlite3.connect(path).execute(
        "PRAGMA table_info(feed_cost_samples)")}
    assert {"bar_ts", "bar_open", "bar_high", "bar_low", "bar_close", "bar_volume",
            "bid", "ask", "account_mode", "source"} <= columns


def test_a_missing_measurement_can_be_stored_after_the_migration(tmp_path):
    path = tmp_path / "feed.sqlite3"
    _v1_store(path)
    row = cost_probe.record_bar("EURUSD", "5m", bar_ts=1_799_999_700, bar_open=100,
                                bar_high=101, bar_low=99, bar_close=100, account_mode="demo",
                                path=path)
    assert row["inserted"] is True
    assert row["spread_pct"] is None and row["cost_per_r"] is None
    assert cost_probe.feed_status(path=path)["bars"] == 1


def test_the_same_bar_is_written_once(tmp_path):
    path = tmp_path / "feed.sqlite3"
    for _ in range(3):
        cost_probe.record_bar("EURUSD", "5m", bar_ts=1_799_999_700, bar_close=100,
                              spread_pct=0.02, stop_pct=1.5, samples=1, account_mode="demo",
                              path=path)
    assert cost_probe.feed_status(path=path)["rows"] == 1
    # A different account at the same bar is a different book, so it is its own row.
    cost_probe.record_bar("EURUSD", "5m", bar_ts=1_799_999_700, bar_close=100,
                          spread_pct=0.02, stop_pct=1.5, samples=1, account_mode="real",
                          path=path)
    assert cost_probe.feed_status(path=path)["rows"] == 2


def test_retention_drops_reconstructible_history_and_keeps_the_measurement(tmp_path):
    path = tmp_path / "feed.sqlite3"
    now = 1_800_000_000
    old = now - 400 * 86400
    recent = now - 10 * 86400
    cost_probe.record_bar("EURUSD", "5m", bar_ts=old, account_mode="demo", source="backfill",
                          path=path)
    cost_probe.record_bar("EURUSD", "5m", bar_ts=recent, account_mode="demo",
                          source="backfill", path=path)
    cost_probe.record_bar("EURUSD", "5m", bar_ts=old + 60, account_mode="demo", source="live",
                          spread_pct=0.02, stop_pct=1.0, samples=1, path=path)
    removed = cost_probe.prune(keep_days_for_backfill=90, path=path, now=now)
    assert removed == {"backfill": 1, "by_frame": 0}
    rows = cost_probe.feed_status(path=path)["by_source"]
    assert rows == {"backfill": 1, "live": 1}
    # An explicit per-frame window is the second lever, and it can drop a live row.
    removed = cost_probe.prune(keep_days_by_frame={"5m": 30}, keep_days_for_backfill=None,
                               path=path, now=now)
    assert removed == {"backfill": 0, "by_frame": 1}
    assert cost_probe.feed_status(path=path)["rows"] == 1
