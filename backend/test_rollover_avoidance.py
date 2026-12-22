"""The rollover rule flattens only where the account's own numbers say it pays, and only on.

Nothing here asserts that the four default symbols are the right four; that is a measurement
(issue #285). What is asserted is the discipline: off by default, unmeasured means hold, a
credit means hold, and the saving is computed from the account's swap rather than a table.
"""
import datetime

import position_manager as pm
import position_supervisor as ps
import rollover_avoidance as ra

# 2026-12-23 is a Wednesday; 20:55 UTC is five minutes before the 21:00 rollover.
WED_2055 = int(datetime.datetime(2026, 12, 23, 20, 55, tzinfo=datetime.timezone.utc).timestamp())
WED_1200 = int(datetime.datetime(2026, 12, 23, 12, 0, tzinfo=datetime.timezone.utc).timestamp())

GOLD = {"swap_long": -47.39, "swap_short": 0.00, "swap_multipliers": "0,0,1,0,0,0,3"}
USDCAD = {"swap_long": 0.00, "swap_short": -6.05, "swap_multipliers": "0,0,0,1,0,0,3"}


def test_the_rule_is_off_unless_it_is_switched_on():
    assert ra.enabled("") is False
    assert ra.enabled("0") is False
    assert ra.enabled("maybe") is False
    assert ra.enabled("1") is True
    verdict = ra.decision(symbol="XAUUSD", direction="BUY", lots=0.01, rules=GOLD,
                          round_trip_cost_usd=0.2575, now=WED_2055)
    assert verdict["flatten"] is False and verdict["reason"] == "rule_off"


def test_gold_is_flattened_before_the_rollover_when_swap_beats_the_round_trip():
    verdict = ra.decision(symbol="XAUUSD", direction="BUY", lots=0.01, rules=GOLD,
                          round_trip_cost_usd=0.2575, now=WED_2055, on=True)
    assert verdict["flatten"] is True
    assert verdict["reason"] == "flatten_before_rollover"
    assert verdict["swap_usd"] == 0.4739
    assert verdict["saving_usd"] == 0.2164
    assert verdict["source"].startswith("account:swap_long=-47.39")


def test_a_symbol_the_measurement_did_not_cover_is_left_alone():
    verdict = ra.decision(symbol="USDCHF", direction="SELL", lots=0.01,
                          rules={"swap_short": -13.39}, round_trip_cost_usd=0.162,
                          now=WED_2055, on=True)
    assert verdict["flatten"] is False and verdict["reason"] == "symbol_not_in_measured_set"


def test_a_swap_smaller_than_the_round_trip_is_not_worth_flattening():
    verdict = ra.decision(symbol="USDCAD", direction="SELL", lots=0.01, rules=USDCAD,
                          round_trip_cost_usd=0.161, now=WED_2055, on=True,
                          allowed={"USDCAD"})
    assert verdict["flatten"] is False
    assert verdict["reason"] == "swap_not_larger_than_round_trip"
    assert verdict["saving_usd"] < 0


def test_outside_the_lead_window_nothing_is_done():
    verdict = ra.decision(symbol="XAUUSD", direction="BUY", lots=0.01, rules=GOLD,
                          round_trip_cost_usd=0.2575, now=WED_1200, on=True)
    assert verdict["flatten"] is False and verdict["reason"] == "outside_window"


def test_unmeasured_swap_holds_rather_than_guesses():
    verdict = ra.decision(symbol="XAUUSD", direction="BUY", lots=0.01, rules=None,
                          round_trip_cost_usd=0.2575, now=WED_2055, on=True)
    assert verdict["flatten"] is False
    assert verdict["reason"].startswith("unmeasured")
    assert verdict["saving_usd"] is None


def test_unmeasured_cost_holds_rather_than_guesses():
    verdict = ra.decision(symbol="XAUUSD", direction="BUY", lots=0.01, rules=GOLD,
                          round_trip_cost_usd=None, now=WED_2055, on=True)
    assert verdict["flatten"] is False
    assert verdict["reason"] == "unmeasured:round_trip_cost"


def test_a_credited_swap_is_never_flattened():
    verdict = ra.decision(symbol="EURUSD", direction="BUY", lots=0.01,
                          rules={"swap_long": 1.5}, round_trip_cost_usd=0.05,
                          now=WED_2055, on=True)
    assert verdict["flatten"] is False and verdict["reason"] == "swap_is_a_credit"


def test_the_multiplier_only_ever_makes_the_saving_larger():
    assert ra.multiplier_for(3, "0,0,1,0,0,0,3")[0] == 1  # 0 is not "free night"
    assert ra.multiplier_for(3, "0,0,1,0,0,0,3")[1] == "multiplier_le_one"
    assert ra.multiplier_for(6, "0,0,1,0,0,0,3")[0] == 3
    assert ra.multiplier_for(0, "garbage")[0] == 1
    assert ra.multiplier_for(0, None)[0] == 1


def test_the_triple_swap_day_triples_what_flattening_saves():
    # The list order is undocumented, so the test builds one with the 3 on the day it asks about.
    later = WED_2055 + 3 * 86400
    idx = (later // 86400 + 3) % 7
    parts = ["0"] * 7
    parts[idx] = "3"
    rules = {"swap_long": -47.39, "swap_multipliers": ",".join(parts)}
    plain = ra.decision(symbol="XAUUSD", direction="BUY", lots=0.01, rules=rules,
                        round_trip_cost_usd=0.2575, now=WED_2055, on=True)
    triple = ra.decision(symbol="XAUUSD", direction="BUY", lots=0.01, rules=rules,
                         round_trip_cost_usd=0.2575, now=later, on=True)
    assert triple["multiplier"] == 3
    assert triple["saving_usd"] == round(plain["saving_usd"] + 2 * plain["swap_usd"], 4)


def test_the_supervisor_still_runs_the_same_pass_when_no_check_is_passed(tmp_path):
    path = tmp_path / "p.db"
    pm.open_position(position_id="p-1", symbol="EURUSD", timeframe="5m", direction="BUY",
                     entry=1.1000, stop_loss=1.0980, take_profit=1.1040, atr=0.0010,
                     opened_at=1000, path=path)
    report = ps.run_pass(
        fetch_candles=lambda s, t: [{"high": 1.1002, "low": 1.0998, "close": 1.1000}],
        close_position=lambda p, r: None, now=2000, path=path)
    assert report["held"] == ["p-1"] and "rollover_flat" not in report


def test_the_supervisor_flattens_on_the_check_and_never_reads_a_candle(tmp_path):
    path = tmp_path / "p.db"
    pm.open_position(position_id="p-1", symbol="XAUUSD", timeframe="5m", direction="BUY",
                     entry=3600.0, stop_loss=3580.0, take_profit=3640.0, atr=2.0,
                     opened_at=1000, path=path)
    fetched = []
    closes = []
    report = ps.run_pass(
        fetch_candles=lambda s, t: fetched.append(s) or [],
        close_position=lambda p, r: closes.append((p["position_id"], r)),
        now=2000, path=path,
        rollover_check=lambda position: {"flatten": True, "reason": "flatten_before_rollover",
                                         "saving_usd": 0.2164, "swap_usd": 0.4739,
                                         "round_trip_usd": 0.2575})
    assert closes == [("p-1", "flatten_before_rollover")]
    assert report["closed"] == [{"position_id": "p-1", "reason": "flatten_before_rollover"}]
    assert report["rollover_flat"][0]["saving_usd"] == 0.2164
    assert fetched == []
    assert pm.open_positions(path) == []


def test_a_table_that_agrees_with_the_account_raises_nothing():
    verdict = ra.decision(symbol="XAUUSD", direction="BUY", lots=0.01,
                          rules={"swap_long": -46.00}, round_trip_cost_usd=0.2575,
                          now=WED_2055, on=True)
    assert verdict["contradiction"] is None


def test_a_table_the_account_contradicts_is_raised_with_both_numbers():
    verdict = ra.decision(symbol="XAUUSD", direction="BUY", lots=0.01,
                          rules={"swap_long": -20.0}, round_trip_cost_usd=0.2575,
                          now=WED_2055, on=True)
    c = verdict["contradiction"]
    assert c["symbol"] == "XAUUSD"
    assert c["table_usd_per_lot"] == 47.39 and c["account_usd_per_lot"] == 20.0
    assert c["ratio"] == 0.422
    # The decision still uses the account's number, not the table's.
    assert verdict["swap_usd"] == 0.2


def test_the_other_side_and_unmeasured_swap_raise_nothing():
    other = ra.decision(symbol="XAUUSD", direction="SELL", lots=0.01,
                        rules={"swap_short": -1.0}, round_trip_cost_usd=0.2575,
                        now=WED_2055, on=True)
    assert other["contradiction"] is None
    missing = ra.decision(symbol="XAUUSD", direction="BUY", lots=0.01, rules={},
                          round_trip_cost_usd=0.2575, now=WED_2055, on=True)
    assert missing["contradiction"] is None
