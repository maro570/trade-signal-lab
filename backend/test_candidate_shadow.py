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


def test_a_candidate_past_its_old_expiry_is_not_settled_as_drift_any_more(tmp_path):
    """The old expiry field no longer decides anything: the stated bar limit does."""
    path = tmp_path / "shadow.db"
    shadow.record({"candidate_id": "c-exp-1", "instrument": "EURUSD", "timeframe": "5m",
                   "direction": "BUY", "entry": "1.1000", "stop_loss": "1.0980",
                   "take_profit": "1.1040", "candle_timestamp": 1000, "expires_at": 1600},
                  created_at=1000, path=path)
    quiet = _bars(3, start=1300)
    assert shadow.resolve(instrument="EURUSD", timeframe="5m", candles=quiet,
                          now_epoch=99_999, path=path) == []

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


def test_a_sell_that_reaches_its_target_is_a_win_and_a_stop_is_a_loss(tmp_path):
    """The raw price move reads backwards on a SELL, so the result is signed by direction."""
    target_path = tmp_path / "target.sqlite3"
    shadow.record(_candidate(), created_at=1100, path=target_path)
    settled = shadow.resolve(instrument="EURUSD", timeframe="5m",
                             candles=[_bar(1060, 1.0995, 1.0975, 1.0980)],
                             now_epoch=1100, path=target_path)[0]
    assert settled["status"] == shadow.TARGET
    assert settled["move_pct"] < 0            # the price fell
    assert settled["result_pct"] > 0          # which is what a SELL wanted

    stop_path = tmp_path / "stop.sqlite3"
    shadow.record(_candidate(), created_at=1100, path=stop_path)
    settled = shadow.resolve(instrument="EURUSD", timeframe="5m",
                             candles=[_bar(1060, 1.1015, 1.0990)],
                             now_epoch=1100, path=stop_path)[0]
    assert settled["status"] == shadow.STOP
    assert settled["move_pct"] > 0            # the price rose
    assert settled["result_pct"] < 0          # which is a loss for a SELL


def test_a_buy_that_reaches_its_target_is_a_win_in_both_numbers(tmp_path):
    buy = _candidate(candidate_id="cand-buy", direction="BUY",
                     stop_loss="1.09900", take_profit="1.10200")
    settled, _path = _resolve([_bar(1060, 1.1025, 1.0995)], 1100, tmp_path, candidate=buy)
    assert settled[0]["status"] == shadow.TARGET
    assert settled[0]["move_pct"] > 0 and settled[0]["result_pct"] > 0


def test_the_summary_separates_the_price_distance_from_the_trade_result(tmp_path):
    """A win and a loss must not average into a number that reads like performance.

    One SELL reaches a target 0.18% away, one SELL is stopped 0.27% away. The raw price
    moves average positive, the trade results average negative: the old column would
    have reported the losing ledger as the stronger one.
    """
    path = tmp_path / "shadow.sqlite3"
    shadow.record(_candidate(candidate_id="cand-win"), created_at=1100, path=path)
    shadow.resolve(instrument="EURUSD", timeframe="5m",
                   candles=[_bar(1060, 1.0995, 1.0975, 1.0980)], now_epoch=1100, path=path)
    shadow.record(_candidate(candidate_id="cand-loss", stop_loss="1.10300",
                             take_profit="1.09800"), created_at=1200, path=path)
    shadow.resolve(instrument="EURUSD", timeframe="5m",
                   candles=[_bar(1060, 1.1035, 1.0990, 1.1025)], now_epoch=1300, path=path)
    summary = shadow.summary(path)
    assert summary["settled"] == 2
    assert summary["targets_hit"] == 1 and summary["stops_hit"] == 1
    assert summary["average_move_pct"] > 0
    assert summary["average_result_pct"] < 0
    assert summary["total_result_pct"] < 0


def test_an_old_row_settled_before_result_pct_existed_is_backfilled(tmp_path):
    path = tmp_path / "shadow.sqlite3"
    shadow.record(_candidate(), created_at=1100, path=path)
    shadow.resolve(instrument="EURUSD", timeframe="5m",
                   candles=[_bar(1060, 1.1015, 1.0990)], now_epoch=1100, path=path)
    db = shadow._connect(path)
    try:
        db.execute("UPDATE shadow_candidates SET result_pct = NULL")
    finally:
        db.close()
    reopened = shadow.summary(path)          # _connect fills the column back in
    assert reopened["stops_hit"] == 1
    assert reopened["average_result_pct"] is not None
    assert reopened["average_result_pct"] < 0


def test_the_cost_is_recorded_with_the_candidate_and_taken_off_the_result(tmp_path):
    """A gross move is not money until the spread comes off it."""
    path = tmp_path / "shadow.sqlite3"
    shadow.record(_candidate(), created_at=1100, path=path,
                  cost={"spread_pct": 0.02, "commission_pct": None, "cost_pct": 0.02,
                        "basis": "observed_spread_only"})
    settled = shadow.resolve(instrument="EURUSD", timeframe="5m",
                             candles=[_bar(1060, 1.0995, 1.0975, 1.0980)],
                             now_epoch=1100, path=path)[0]
    assert settled["result_pct"] > 0
    summary = shadow.summary(path)
    assert summary["net_sample"] == 1
    assert summary["average_net_result_pct"] < summary["average_result_pct"]
    assert summary["cost_basis"] == {"observed_spread_only": 1}


def test_an_unobserved_cost_leaves_the_net_unknown_rather_than_free(tmp_path):
    path = tmp_path / "shadow.sqlite3"
    shadow.record(_candidate(), created_at=1100, path=path)
    shadow.resolve(instrument="EURUSD", timeframe="5m",
                   candles=[_bar(1060, 1.0995, 1.0975, 1.0980)], now_epoch=1100, path=path)
    summary = shadow.summary(path)
    assert summary["settled"] == 1
    assert summary["average_result_pct"] is not None
    assert summary["average_net_result_pct"] is None      # not the gross number relabelled
    assert summary["net_sample"] == 0
    assert summary["cost_basis"] == {"unobserved": 1}


def test_a_cost_bigger_than_the_move_turns_a_win_into_a_loss(tmp_path):
    path = tmp_path / "shadow.sqlite3"
    shadow.record(_candidate(), created_at=1100, path=path,
                  cost={"spread_pct": 0.5, "commission_pct": None, "cost_pct": 0.5,
                        "basis": "observed_spread_only"})
    shadow.resolve(instrument="EURUSD", timeframe="5m",
                   candles=[_bar(1060, 1.0995, 1.0975, 1.0980)], now_epoch=1100, path=path)
    summary = shadow.summary(path)
    assert summary["targets_hit"] == 1
    assert summary["average_result_pct"] > 0
    assert summary["average_net_result_pct"] < 0


def test_the_tally_carries_the_sample_and_refuses_a_verdict_below_it():
    six = shadow.sample_verdict(6)
    assert six["verdict"] == "no_conclusion_yet"
    assert six["settled"] == 6 and six["required"] == 50
    assert "Too few" in six["statement"]

    first = shadow.sample_verdict(50)
    assert first["verdict"] == "provisional"

    firm = shadow.sample_verdict(120)
    assert firm["verdict"] == "readable"


def test_a_finished_ledger_reports_its_sample_beside_its_numbers(tmp_path):
    path = tmp_path / "shadow.sqlite3"
    shadow.record(_candidate(), created_at=1100, path=path)
    shadow.resolve(instrument="EURUSD", timeframe="5m",
                   candles=[_bar(1060, 1.0995, 1.0975, 1.0980)], now_epoch=1100, path=path)
    summary = shadow.summary(path)
    assert summary["settled"] == 1
    assert summary["sample"]["verdict"] == "no_conclusion_yet"
    assert summary["sample"]["settled"] == 1


def test_the_planned_payoff_and_the_firing_family_are_on_the_row(tmp_path):
    """The ratio and the family live on the row, so the sample can be split by both."""
    path = tmp_path / "shadow.db"
    candidate = {"candidate_id": "c-rr-1", "instrument": "EURUSD", "timeframe": "5m",
                 "direction": "BUY", "entry": "1.1000", "stop_loss": "1.0980",
                 "take_profit": "1.1040", "candle_timestamp": 1000, "expires_at": 4000}
    row = shadow.record(candidate, created_at=1000, path=path,
                                  dominant_strategy="donchian_atr_breakout")
    assert row["risk_reward"] == 2.0                    # 40 pips of reward, 20 of risk
    assert row["dominant_strategy"] == "donchian_atr_breakout"
    tally = shadow.summary(path)
    assert tally["candidates"] == 1


def test_an_existing_ledger_gains_the_new_columns(tmp_path):
    """A ledger written before these columns existed gains them without losing its rows."""
    import sqlite3
    path = tmp_path / "old.db"
    candidate = {"candidate_id": "c-old-1", "instrument": "EURUSD", "timeframe": "5m",
                 "direction": "SELL", "entry": "1.1000", "stop_loss": "1.1020",
                 "take_profit": "1.0960", "candle_timestamp": 1000, "expires_at": 4000}
    shadow.record(candidate, created_at=1000, path=path)
    db = sqlite3.connect(path)
    db.execute("ALTER TABLE shadow_candidates DROP COLUMN risk_reward")
    db.execute("ALTER TABLE shadow_candidates DROP COLUMN dominant_strategy")
    db.commit(); db.close()
    row = shadow.record(dict(candidate, candidate_id="c-old-2"), created_at=2000, path=path,
                        dominant_strategy="macd_roc_momentum")
    assert row["risk_reward"] == 2.0
    assert row["dominant_strategy"] == "macd_roc_momentum"
    assert shadow.summary(path)["candidates"] == 2


def _bars(count, *, start=2000, high=1.1005, low=1.0995, close=1.1000, step=300):
    return [{"timestamp": start + index * step, "high": high, "low": low, "close": close}
            for index in range(count)]


def test_a_candidate_follows_its_bracket_and_is_not_settled_after_two_bars(tmp_path):
    """The old rule expired after 2 x interval and recorded drift, not the trade."""
    path = tmp_path / "shadow.db"
    candidate = {"candidate_id": "c-bracket-1", "instrument": "EURUSD", "timeframe": "5m",
                 "direction": "BUY", "entry": "1.1000", "stop_loss": "1.0980",
                 "take_profit": "1.1040", "candle_timestamp": 1000, "expires_at": 1600}
    shadow.record(candidate, created_at=1000, path=path)
    # Three bars that touch neither level: the old expiry would have settled this as drift.
    quiet = _bars(3, start=1300)
    settled = shadow.resolve(instrument="EURUSD", timeframe="5m", candles=quiet,
                             now_epoch=5000, path=path)
    assert settled == []
    row = shadow.open_candidates(path=path)[0] if hasattr(shadow, "open_candidates") else None
    # And the target still settles it when it is reached.
    reached = _bars(3, start=1300, high=1.1045, low=1.0999, close=1.1040)
    settled = shadow.resolve(instrument="EURUSD", timeframe="5m", candles=reached,
                             now_epoch=6000, path=path)
    assert settled[0]["status"] == "target"
    assert settled[0]["settlement_rule"] == shadow.SETTLEMENT_RULE


def test_the_time_limit_is_a_stated_number_of_bars(tmp_path):
    path = tmp_path / "shadow.db"
    candidate = {"candidate_id": "c-limit-1", "instrument": "EURUSD", "timeframe": "5m",
                 "direction": "BUY", "entry": "1.1000", "stop_loss": "1.0980",
                 "take_profit": "1.1040", "candle_timestamp": 1000, "expires_at": 1600}
    shadow.record(candidate, created_at=1000, path=path)
    short = _bars(shadow.SHADOW_TIME_LIMIT_BARS - 1, start=1300)
    assert shadow.resolve(instrument="EURUSD", timeframe="5m", candles=short,
                          now_epoch=9000, path=path) == []
    long_enough = _bars(shadow.SHADOW_TIME_LIMIT_BARS, start=1300)
    settled = shadow.resolve(instrument="EURUSD", timeframe="5m", candles=long_enough,
                             now_epoch=9000, path=path)
    assert settled[0]["status"] == "expired_untouched"
    assert settled[0]["bars_to_resolution"] == shadow.SHADOW_TIME_LIMIT_BARS
    assert settled[0]["resolution_note"] == "time_limit_reached_without_touching_a_level"


def test_a_candle_that_touches_both_levels_is_the_loss(tmp_path):
    path = tmp_path / "shadow.db"
    candidate = {"candidate_id": "c-both-1", "instrument": "EURUSD", "timeframe": "5m",
                 "direction": "BUY", "entry": "1.1000", "stop_loss": "1.0980",
                 "take_profit": "1.1040", "candle_timestamp": 1000, "expires_at": 9000}
    shadow.record(candidate, created_at=1000, path=path)
    both = _bars(1, start=1300, high=1.1050, low=1.0970, close=1.1000)
    settled = shadow.resolve(instrument="EURUSD", timeframe="5m", candles=both,
                             now_epoch=5000, path=path)
    assert settled[0]["status"] == "stop"
    assert settled[0]["resolution_note"] == "both_levels_in_one_candle"


def test_rows_settled_before_the_stated_limit_are_marked_legacy(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    shadow.record({"candidate_id": "c-old-1", "instrument": "EURUSD", "timeframe": "5m",
                   "direction": "BUY", "entry": "1.1000", "stop_loss": "1.0980",
                   "take_profit": "1.1040", "candle_timestamp": 1000, "expires_at": 1600},
                  created_at=1000, path=path)
    db = sqlite3.connect(path)
    db.execute("ALTER TABLE shadow_candidates DROP COLUMN settlement_rule")
    db.execute("UPDATE shadow_candidates SET status = 'expired_untouched'")
    db.commit(); db.close()
    shadow.summary(path)          # any open of the ledger runs the migration
    db = sqlite3.connect(path)
    rule = db.execute("SELECT settlement_rule FROM shadow_candidates").fetchone()[0]
    db.close()
    assert rule == shadow.LEGACY_SETTLEMENT_RULE


# The eligibility rule has to leave evidence behind: an ineligible candidate is still a row,
# marked ineligible with its cost per R, rather than a candidate that never existed.
def _recorded(cost, tmp_path, **overrides):
    path = tmp_path / "shadow.sqlite3"
    return shadow.record(_candidate(**overrides), created_at=1100, cost=cost, path=path), path


def test_a_recorded_candidate_carries_its_cost_per_r_and_verdict(tmp_path):
    row, _ = _recorded({"spread_pct": 0.05, "basis": "tick"}, tmp_path)
    # entry 1.10000, stop 1.10100 -> 0.0909% of price; spread 0.05% -> 0.55 R.
    assert row["cost_per_r"] == 0.55
    assert row["eligible"] == 0


def test_a_cheap_candidate_is_recorded_as_eligible(tmp_path):
    row, _ = _recorded({"spread_pct": 0.005, "basis": "tick"}, tmp_path)
    assert row["cost_per_r"] == 0.055
    assert row["eligible"] == 1


def test_an_unobserved_spread_leaves_the_verdict_unknown_not_eligible(tmp_path):
    row, _ = _recorded({"spread_pct": None, "basis": "unobserved"}, tmp_path)
    assert row["cost_per_r"] is None
    assert row["eligible"] is None


def test_the_ledger_scores_rows_recorded_before_the_rule_existed(tmp_path):
    import sqlite3
    _, path = _recorded({"spread_pct": 0.05, "basis": "tick"}, tmp_path)
    db = sqlite3.connect(path)
    db.execute("UPDATE shadow_candidates SET cost_per_r = NULL, eligible = NULL, "
               "ineligible_reason = NULL")
    db.commit()
    db.close()
    shadow.summary(path=path)          # any connection runs the migration
    db = sqlite3.connect(path)
    row = db.execute("SELECT cost_per_r, eligible FROM shadow_candidates").fetchone()
    db.close()
    assert row == (0.55, 0)
