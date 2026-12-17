"""The shadow ledger measures candidates without ever placing one."""
import candidate_shadow as shadow


def _candidate(**overrides):
    base = {
        "candidate_id": "cand-1", "account_mode": "demo", "instrument": "EURUSD",
        "timeframe": "5m", "direction": "SELL", "entry": "1.10000",
        "stop_loss": "1.10100", "take_profit": "1.09800", "volume": "0.04",
        "notional": "4266.60", "strategy_score": 3.0, "strategy_agreement_ratio": 1.0,
        "candle_timestamp": 1000, "expires_at": 2000,
    }
    base.update(overrides)
    return base


def _bar(stamp, high, low, close=1.0995):
    return {"timestamp": stamp, "high": high, "low": low, "close": close}


def _resolve(candles, now, tmp_path, candidate=None):
    path = tmp_path / "shadow.sqlite3"
    shadow.record(candidate or _candidate(), created_at=1100, path=path)
    return shadow.resolve(instrument="EURUSD", timeframe="5m", candles=candles,
                          now_epoch=now, path=path), path


def test_a_candidate_that_reaches_its_target_first_is_recorded_as_a_target(tmp_path):
    settled, path = _resolve([_bar(1060, 1.0995, 1.0975, 1.0980)], 1100, tmp_path)
    assert [row["status"] for row in settled] == [shadow.TARGET]
    assert settled[0]["resolved_price"] == 1.098
    assert settled[0]["bars_to_resolution"] == 1
    assert shadow.summary(path)["targets_hit"] == 1


def test_a_candidate_that_reaches_its_stop_first_is_recorded_as_a_stop(tmp_path):
    settled, path = _resolve([_bar(1060, 1.1015, 1.0990)], 1100, tmp_path)
    assert [row["status"] for row in settled] == [shadow.STOP]
    summary = shadow.summary(path)
    assert summary["stops_hit"] == 1 and summary["targets_hit"] == 0


def test_a_bar_that_touches_both_levels_counts_against_the_candidate(tmp_path):
    settled, _path = _resolve([_bar(1060, 1.1015, 1.0975)], 1100, tmp_path)
    assert [row["status"] for row in settled] == [shadow.STOP]
    assert settled[0]["resolution_note"] == "both_levels_in_one_candle"


def test_a_candidate_stays_open_until_a_level_is_reached(tmp_path):
    settled, path = _resolve([_bar(1060, 1.1005, 1.0995)], 1500, tmp_path)
    assert settled == []
    assert shadow.summary(path)["open"] == 1


def test_a_candidate_past_its_expiry_expires_untouched_at_the_last_close(tmp_path):
    settled, path = _resolve([_bar(1060, 1.1005, 1.0995, 1.0998)], 2100, tmp_path)
    assert [row["status"] for row in settled] == [shadow.EXPIRED]
    assert settled[0]["resolved_price"] == 1.0998
    assert shadow.summary(path)["expired_untouched"] == 1


def test_candles_before_the_candidate_are_ignored(tmp_path):
    settled, _path = _resolve([_bar(900, 1.1015, 1.0975)], 1500, tmp_path)
    assert settled == []


def test_a_buy_candidate_measures_its_levels_the_other_way_round(tmp_path):
    buy = _candidate(candidate_id="cand-buy", direction="BUY",
                     stop_loss="1.09900", take_profit="1.10200")
    settled, _path = _resolve([_bar(1060, 1.1025, 1.0995)], 1100, tmp_path, candidate=buy)
    assert [row["status"] for row in settled] == [shadow.TARGET]


def test_recording_the_same_candidate_twice_keeps_one_row(tmp_path):
    path = tmp_path / "shadow.sqlite3"
    shadow.record(_candidate(), created_at=1100, path=path)
    shadow.record(_candidate(), created_at=1200, path=path)
    assert shadow.summary(path)["candidates"] == 1


def test_the_ledger_survives_a_new_connection(tmp_path):
    settled, path = _resolve([_bar(1060, 1.0995, 1.0975, 1.0980)], 1100, tmp_path)
    assert len(settled) == 1
    reopened = shadow.summary(path)
    assert {key: reopened[key] for key in
            ("candidates", "open", "targets_hit", "stops_hit", "expired_untouched")} == {
        "candidates": 1, "open": 0, "targets_hit": 1, "stops_hit": 0, "expired_untouched": 0}
    assert reopened["average_move_pct"] < 0


def test_a_candidate_without_levels_is_refused(tmp_path):
    broken = _candidate(entry="")
    try:
        shadow.record(broken, path=tmp_path / "shadow.sqlite3")
    except ValueError as exc:
        assert "levels_required" in str(exc)
    else:
        raise AssertionError("a candidate without levels must not be recorded")


def test_the_tally_splits_settled_outcomes_by_each_opinion(tmp_path):
    """The number that decides whether an opinion is worth keeping."""
    path = tmp_path / "shadow.sqlite3"
    shadow.record(_candidate(), created_at=1100, path=path,
                  veto={"verdict": "approve", "provider": "groq", "status": "ok"},
                  local_veto={"verdict": "veto", "model": "qwen2.5-0.5b-instruct", "status": "ok"})
    shadow.resolve(instrument="EURUSD", timeframe="5m",
                   candles=[_bar(1060, 1.0995, 1.0975, 1.0980)], now_epoch=1100, path=path)
    summary = shadow.summary(path)
    assert summary["by_opinion"]["provider"]["approve"][shadow.TARGET] == 1
    assert summary["by_opinion"]["local"]["veto"][shadow.TARGET] == 1
    assert summary["by_opinion"]["local"]["veto"]["settled"] == 1
    assert summary["by_opinion"]["local"]["veto"]["average_move_pct"] is not None
