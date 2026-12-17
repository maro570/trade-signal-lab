"""Conviction is measured from agreement, and no line is drawn until the sample can carry it."""
import conviction


def test_the_score_is_forecast_magnitude_against_atr_plus_the_margin_over_the_floor():
    # Forecast equals the ATR (magnitude term 1.0), confluence at 6.0 against a 3.0 floor
    # (margin term 1.0): 0.6 + 0.4.
    assert conviction.score(forecast_pct=0.02, atr_pct=0.02, strategy_score=6.0) == 1.0
    # A small forecast barely above the floor scores near zero.
    assert conviction.score(forecast_pct=0.001, atr_pct=0.02, strategy_score=3.1) < 0.05


def test_an_unmeasured_score_is_none_rather_than_zero():
    assert conviction.score(forecast_pct=0.01, atr_pct=0.0, strategy_score=4.0) is None
    assert conviction.score(forecast_pct=None, atr_pct=0.01, strategy_score=4.0) is None
    assert conviction.score(forecast_pct=0.01, atr_pct=0.01, strategy_score="x") is None


def test_agreement_is_kept_as_context_and_is_not_the_score():
    context = conviction.agreement_context(engines_agreeing=8, engines_total=8,
                                           strategy_agreement_ratio=1.0)
    assert context == {"engine_share": 1.0, "strategy_share": 1.0}
    # Two candidates that differ only in magnitude score differently despite identical
    # agreement, which is the whole point of moving the score off agreement.
    low = conviction.score(forecast_pct=0.002, atr_pct=0.02, strategy_score=3.5)
    high = conviction.score(forecast_pct=0.02, atr_pct=0.02, strategy_score=3.5)
    assert high > low


def test_agreement_is_read_from_the_engines_when_they_report_a_direction():
    report = {"engines": [{"engine_id": "a", "direction": "BUY"}, {"engine_id": "b", "direction": "BUY"},
                          {"engine_id": "c", "direction": "SELL"}]}
    assert conviction.engines_agreeing(report, "BUY") == 2
    assert conviction.engines_total(report) == 3
    assert conviction.engines_agreeing({"engines_succeeded": 8}, "BUY") is None


def test_the_shipped_threshold_filters_nothing():
    assert conviction.threshold_default() == 0.0
    assert conviction.passes(0.0, conviction.threshold_default()) is True
    assert conviction.passes(None, conviction.threshold_default()) is True


def test_a_real_line_keeps_an_unknown_score_out():
    assert conviction.passes(0.9, 0.5) is True
    assert conviction.passes(0.4, 0.5) is False
    assert conviction.passes(None, 0.5) is False


def test_the_threshold_is_not_learned_from_a_sample_that_cannot_carry_it():
    rows = [{"conviction": 0.5, "result_pct": 0.1}] * 5
    learned = conviction.learned_threshold(rows)
    assert learned["learned"] is False
    assert learned["reason"] == "sample_too_small_to_learn_a_threshold"
    assert learned["threshold"] == 0.0
    assert learned["required"] == conviction.MIN_SETTLED_FOR_LEARNED_THRESHOLD


def test_a_full_sample_puts_the_line_where_the_best_fifth_starts():
    rows = [{"conviction": round(0.10 + index * 0.01, 3)} for index in range(40)]
    learned = conviction.learned_threshold(rows)
    assert learned["learned"] is True
    assert learned["settled"] == 40
    # 40 rows, top fifth is 8: the eighth-best conviction is the line.
    assert learned["threshold"] == round(0.10 + 32 * 0.01, 3)


def test_the_ledger_stores_the_conviction_beside_the_outcome(tmp_path):
    import candidate_shadow as shadow
    path = tmp_path / "shadow.db"
    candidate = {"candidate_id": "c-conv-1", "instrument": "EURUSD", "timeframe": "5m",
                 "direction": "BUY", "entry": "1.1000", "stop_loss": "1.0980",
                 "take_profit": "1.1040", "candle_timestamp": 1000, "expires_at": 4000,
                 "strategy_agreement_ratio": 1.0}
    row = shadow.record(candidate, created_at=1000, path=path, conviction_score=0.85)
    assert row["conviction"] == 0.85
    assert row["risk_reward"] == 2.0


def test_the_shipped_line_leaves_every_candidate_in(tmp_path):
    import candidate_shadow as shadow
    path = tmp_path / "shadow.db"
    candidate = {"candidate_id": "c-conv-2", "instrument": "EURUSD", "timeframe": "5m",
                 "direction": "BUY", "entry": "1.1000", "stop_loss": "1.0980",
                 "take_profit": "1.1040", "candle_timestamp": 1000, "expires_at": 4000}
    assert conviction.passes(0.1, conviction.threshold_default()) is True
    row = shadow.record(candidate, created_at=1000, path=path)
    assert row["conviction"] is None          # unmeasured, not zero


def test_the_magnitude_term_is_net_of_the_instruments_own_cost():
    gross = conviction.score(forecast_pct=0.05, atr_pct=0.05, strategy_score=4.0)
    net = conviction.score(forecast_pct=0.05, atr_pct=0.05, strategy_score=4.0, cost_pct=0.02)
    assert net < gross
    # Silver's observed spread against a small forecast scores nothing on magnitude.
    eaten = conviction.describe(forecast_pct=0.03, atr_pct=0.05, strategy_score=4.0,
                                cost_pct=0.0396)
    assert eaten["net_forecast_pct"] == 0.0
    assert eaten["cost_applied"] is True


def test_a_cost_is_per_instrument_not_shared():
    same_forecast = dict(forecast_pct=0.04, atr_pct=0.05, strategy_score=4.0)
    yen = conviction.score(cost_pct=0.0106, **same_forecast)
    silver = conviction.score(cost_pct=0.0396, **same_forecast)
    assert yen > silver


def test_an_unobserved_cost_is_recorded_as_gross_rather_than_assumed():
    detail = conviction.describe(forecast_pct=0.04, atr_pct=0.05, strategy_score=4.0,
                                 cost_pct=None)
    assert detail["cost_applied"] is False
    assert detail["cost_pct"] == 0.0
    assert detail["net_forecast_pct"] == 0.04
    assert detail["score"] == conviction.score(forecast_pct=0.04, atr_pct=0.05,
                                               strategy_score=4.0)
