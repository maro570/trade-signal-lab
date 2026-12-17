"""The broker's throttling is the live ceiling, so it is counted where it happens.

A proxy read later from logs is the kind of number that gets argued about; one counter beside
the fetch stats is not.
"""
import main


def _reset():
    main._RATE_LIMIT_STATS.update({"total": 0, "last_at": 0, "by_hour": {}, "by_scope": {}})


def test_each_cooldown_is_counted_with_its_hour_and_its_cause():
    _reset()
    main._note_rate_limit("scan_fetch", 60, now=1_800_000_100)
    main._note_rate_limit("scan_fetch", 60, now=1_800_000_200)
    main._note_rate_limit("auto_cycle", 30, now=1_800_004_000)
    stats = main.rate_limit_stats()
    assert stats["total"] == 3
    assert stats["by_scope"] == {"scan_fetch": 2, "auto_cycle": 1}
    assert list(stats["by_hour"].values()) == [2, 1]      # two buckets, two hours
    assert stats["last_at"] == 1_800_004_000


def test_only_the_last_day_of_hours_is_kept():
    _reset()
    for hour in range(30):
        main._note_rate_limit("scan_fetch", 60, now=1_800_000_000 + hour * 3600)
    stats = main.rate_limit_stats()
    assert len(stats["by_hour"]) == 24
    assert stats["total"] == 30                            # the total is not windowed


def test_the_counter_is_readable_from_the_scan_scope():
    _reset()
    main._note_rate_limit("scan_fetch", 60, now=1_800_000_100)
    assert main.rate_limit_stats()["total"] == 1
