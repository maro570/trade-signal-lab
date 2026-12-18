"""Net dollar exposure: EURUSD and USDJPY are one bet, and the cap must see that."""
import pytest

import dollar_exposure as de


def test_the_dollar_sign_is_read_from_the_pair_not_from_the_direction_label():
    assert de.dollar_sign("USDJPY") == 1
    assert de.dollar_sign("EURUSD") == -1
    assert de.dollar_sign("EURJPY") == 0
    assert de.dollar_sign("XAUUSD") == -1


def test_two_positions_on_the_same_dollar_bet_add_up_instead_of_cancelling():
    positions = [
        {"instrument": "EURUSD", "volume": "0.10", "price": "1.10", "contract_size": 100000},
        {"instrument": "XAUUSD", "volume": "0.10", "price": "2000", "contract_size": 100},
    ]
    net = de.net_usd_exposure(positions)
    # Both are short dollars: -11,000 and -20,000.
    assert net["net"] == -31000
    assert net["unreadable"] == 0


def test_opposite_dollar_bets_net_out():
    positions = [
        {"instrument": "EURUSD", "volume": "0.10", "price": "1.10", "contract_size": 100000},
        {"instrument": "USDJPY", "volume": "0.11", "price": "1.00", "contract_size": 100000},
    ]
    net = de.net_usd_exposure(positions)
    assert net["net"] == 0


def test_a_candidate_that_would_double_the_dollar_bet_is_refused():
    book = [{"instrument": "EURUSD", "volume": "0.10", "price": "1.10", "contract_size": 100000}]
    candidate = {"instrument": "XAUUSD", "volume": "0.10", "price": "2000", "contract_size": 100}
    result = de.check(book, "10000", candidate=candidate)
    assert result["allowed"] is False
    assert result["reason"] == "net_usd_exposure_same_side"
    assert result["projected_usd"] == "-31000.00"


def test_the_same_book_without_the_candidate_is_inside_the_cap():
    book = [{"instrument": "EURUSD", "volume": "0.10", "price": "1.10", "contract_size": 100000}]
    assert de.check(book, "20000")["allowed"] is True


def test_a_candidate_on_the_other_dollar_side_is_allowed():
    book = [{"instrument": "EURUSD", "volume": "0.10", "price": "1.10", "contract_size": 100000}]
    candidate = {"instrument": "USDJPY", "volume": "0.10", "price": "150", "contract_size": 100000}
    assert de.check(book, "1000", candidate=candidate)["allowed"] is True


def test_a_notional_cap_can_be_turned_on_when_an_operator_wants_one():
    book = [{"instrument": "EURUSD", "volume": "0.10", "price": "1.10", "contract_size": 100000}]
    candidate = {"instrument": "USDJPY", "volume": "0.10", "price": "150", "contract_size": 100000}
    assert de.check(book, "1000", candidate=candidate, cap=50)["allowed"] is False


def test_an_unreadable_equity_fails_closed_when_a_notional_cap_is_set():
    result = de.check([], "not-a-number", cap=100)
    assert result["allowed"] is False
    assert result["reason"] == "equity_unreadable_for_exposure_cap"


def test_the_cap_can_be_configured_but_not_unbounded(monkeypatch):
    monkeypatch.setenv(de.EXPOSURE_CAP_ENV, "250")
    assert de.cap_pct() == 250
    monkeypatch.setenv(de.EXPOSURE_CAP_ENV, "99999")
    assert de.cap_pct() == 1000
    monkeypatch.setenv(de.EXPOSURE_CAP_ENV, "nonsense")
    assert de.cap_pct() == de.DEFAULT_CAP_PCT == 0.0
