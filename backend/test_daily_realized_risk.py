from datetime import datetime, timezone
from decimal import Decimal

import pytest

from daily_realized_risk import fetch_today_deal_pages, evaluate_daily_loss


NOW = datetime.now(timezone.utc)


def deal(deal_id, deal_type, *, amount=None, commission=None, currency="USD"):
    row = {
        "event_time": NOW.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "deal": {
            "deal_id": str(deal_id),
            "type": deal_type,
            "commission": commission,
        },
    }
    if amount is not None:
        row["deal"]["profit"] = {"amount": str(amount), "currency": currency}
    if deal_type in {"swap_fee", "admin_fee"}:
        row["deal"]["position_id"] = "12345"
    return row


def evaluate(items, *, balance="983", equity="983", limit="2"):
    return evaluate_daily_loss(
        [{"items": items, "has_more": False}],
        balance=balance,
        equity=equity,
        account_currency="USD",
        max_loss_pct=limit,
        now=NOW,
    )


def test_daily_realized_loss_includes_close_profit_open_and_close_commission():
    rows = [
        deal(1, "open", commission="-0.50"),
        deal(2, "close", amount="-15.00", commission="-0.50"),
        deal(3, "swap_fee", amount="-1.00"),
    ]
    result = evaluate(rows)
    assert Decimal(result["realized_pnl"]) == Decimal("-17.00")
    assert Decimal(result["day_start_balance"]) == Decimal("1000.00")
    assert result["breached"] is False


def test_daily_loss_includes_current_floating_loss_and_trips_limit():
    rows = [
        deal(1, "open", commission="-0.50"),
        deal(2, "close", amount="-15.00", commission="-0.50"),
        deal(3, "swap_fee", amount="-1.00"),
    ]
    result = evaluate(rows, balance="983", equity="978")
    assert Decimal(result["floating_pnl"]) == Decimal("-5")
    assert Decimal(result["daily_total_pnl"]) == Decimal("-22.00")
    assert result["breached"] is True


def test_daily_profit_does_not_trip_loss_limit():
    result = evaluate([deal(1, "close", amount="25.00", commission="-1.00")],
                      balance="1024", equity="1024")
    assert Decimal(result["realized_pnl"]) == Decimal("24.00")
    assert result["breached"] is False


def test_duplicate_deal_across_pages_is_counted_once():
    row = deal(7, "close", amount="-3.00")
    result = evaluate_daily_loss(
        [{"items": [row], "has_more": False}, {"items": [row], "has_more": False}],
        balance="997", equity="997", account_currency="USD",
        max_loss_pct="2", now=NOW,
    )
    assert result["deal_count"] == 1
    assert result["realized_pnl"] == "-3.00"


def test_conflicting_duplicate_deal_fails_closed():
    first = deal(7, "close", amount="-3.00")
    second = deal(7, "close", amount="-4.00")
    with pytest.raises(ValueError, match="duplicate_conflict"):
        evaluate_daily_loss(
            [{"items": [first, second], "has_more": False}],
            balance="993", equity="993", account_currency="USD",
            max_loss_pct="2", now=NOW,
        )


def test_balance_operation_fails_closed():
    with pytest.raises(ValueError, match="balance_operation"):
        evaluate([deal(9, "balance", amount="100")])


def test_missing_profit_or_currency_mismatch_fails_closed():
    with pytest.raises(ValueError, match="profit_unavailable"):
        evaluate([deal(1, "close")])
    with pytest.raises(ValueError, match="currency_mismatch"):
        evaluate([deal(2, "close", amount="-1", currency="EUR")])


def test_history_pagination_is_complete_and_uses_opaque_cursor():
    class Client:
        def __init__(self):
            self.calls = []

        def read_deals(self, **kwargs):
            self.calls.append(kwargs)
            if len(self.calls) == 1:
                return {"items": [], "has_more": True, "next_cursor": "opaque/cursor"}
            return {"items": [], "has_more": False}

    client = Client()
    pages = fetch_today_deal_pages(client, NOW)
    assert len(pages) == 2
    day_start = NOW.replace(hour=0, minute=0, second=0, microsecond=0)
    assert client.calls[0] == {
        "from_time": day_start.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "limit": 200,
    }
    assert client.calls[1] == {"cursor": "opaque/cursor", "limit": 200}


def test_incomplete_or_repeating_history_cursor_fails_closed():
    class Client:
        def __init__(self):
            self.calls = 0

        def read_deals(self, **kwargs):
            self.calls += 1
            return {"items": [], "has_more": True, "next_cursor": "same"}

    with pytest.raises(ValueError, match="cursor_invalid"):
        fetch_today_deal_pages(Client(), NOW)


def test_daily_loss_limit_cannot_exceed_the_module_ceiling():
    """The ceiling moved to 20% with the owner's real-book decision; it is still a ceiling."""
    from daily_realized_risk import MAX_DAILY_LOSS_PCT
    assert MAX_DAILY_LOSS_PCT == 20.0
    with pytest.raises(ValueError, match="daily_loss_limit_configuration_invalid"):
        evaluate([deal(77, "close", amount="-1.00")], limit="20.01")
    # A 20% limit is evaluated rather than refused: it is the approved real-book guard.
    assert evaluate([deal(78, "close", amount="-1.00")], limit="20")["breached"] is False


def test_daily_loss_rejects_naive_clock_and_invalid_balance():
    with pytest.raises(ValueError, match="timezone_aware"):
        evaluate_daily_loss([], balance="100", equity="100", account_currency="USD",
                            max_loss_pct="2", now=datetime(2026, 11, 29))
    with pytest.raises(ValueError, match="account_balance"):
        evaluate_daily_loss([], balance="not-a-number", equity="100", account_currency="USD",
                            max_loss_pct="2", now=NOW)


def test_positive_commission_magnitude_is_still_treated_as_a_cost():
    result = evaluate([deal(11, "open", commission="0.75"),
                       deal(12, "close", amount="0.00", commission="0.25")],
                      balance="999", equity="999")
    assert Decimal(result["realized_pnl"]) == Decimal("-1.00")


def test_pretrade_order_builder_blocks_when_realized_daily_loss_limit_is_breached(
    tmp_path, monkeypatch
):
    import main
    import auto_live
    import exness_live
    from types import SimpleNamespace

    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "risk.db"))
    # The guard is per book now, so a real-book test sets the real book's knob: a 2% threshold
    # on a 983 balance with -21.50 realized is a breach.
    monkeypatch.setenv("LIVE_AUTO_MAX_DAILY_LOSS_PCT_REAL", "2")
    auto_live.set_state(armed="1", halted_reason="")
    monkeypatch.setattr(
        auto_live, "compute_levels",
        lambda *args, **kwargs: {
            "entry": "1.10000", "stop_loss": "1.09850", "take_profit": "1.10200"
        },
    )
    monkeypatch.setattr(
        auto_live, "size_position",
        lambda *args, **kwargs: {
            "volume": "0.01", "notional": "1100.00", "requested_notional": "1100.00",
            "clamped": "none", "volume_min": "0.01", "volume_max": "200",
            "volume_cap": "0.10",
        },
    )
    monkeypatch.setattr(exness_live, "validate_instrument_volume", lambda *args, **kwargs: None)
    monkeypatch.setattr(exness_live, "validate_price_precision", lambda *args, **kwargs: None)

    class Client:
        def read_account(self):
            return {"settings": {"currency": "USD", "trade_mode": "enabled",
                                 "account_status": "active"}}

        def read_snapshot(self):
            return {"positions": [], "account_state": {"balance": "983",
                                                        "equity": "983"}}

        def read_deals(self, **kwargs):
            return {"items": [
                deal(21, "close", amount="-21.00", commission="-0.50")
            ], "has_more": False}

        def read_instrument_conditions(self, instrument):
            raise AssertionError("risk gate must run before instrument order preparation")

    candles = [SimpleNamespace(open=1.1, high=1.101, low=1.099, close=1.1)]
    with pytest.raises(ValueError, match="daily_realized_loss_limit_reached"):
        main._auto_live_prepare_order(
            Client(),
            {"instrument": "EURUSD", "direction": "BUY",
             "reference_price": 1.1, "strategy_atr": 0.001},
            candles,
            {"position_value": "1100", "account_mode": "real"},
        )
    state = auto_live.get_state()
    assert state["armed"] == "0"
    assert state["halted_reason"] == "daily_realized_loss_limit_reached"


def test_pretrade_order_builder_fails_closed_when_deal_history_is_unavailable(
    tmp_path, monkeypatch
):
    import main
    import auto_live

    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "history-error.db"))
    auto_live.set_state(armed="1", halted_reason="")

    class Client:
        def read_account(self):
            return {"settings": {"currency": "USD", "trade_mode": "enabled",
                                 "account_status": "active"}}

        def read_snapshot(self):
            return {"positions": [], "account_state": {"balance": "1000",
                                                        "equity": "1000"}}

        def read_deals(self, **kwargs):
            raise RuntimeError("history temporarily unavailable")

    candles = [type("Candle", (), {"open": 1.1, "high": 1.101,
                                   "low": 1.099, "close": 1.1})()]
    with pytest.raises(ValueError, match="daily_realized_pnl_unavailable"):
        main._auto_live_prepare_order(
            Client(),
            {"instrument": "EURUSD", "direction": "BUY",
             "reference_price": 1.1, "strategy_atr": 0.001},
            candles,
            {"position_value": "1100", "account_mode": "real"},
        )
    state = auto_live.get_state()
    assert state["armed"] == "0"
    assert state["halted_reason"] == "daily_realized_pnl_unavailable"


def test_manual_exness_entry_uses_the_same_daily_realized_loss_gate(monkeypatch, tmp_path):
    import main
    from fastapi.testclient import TestClient

    monkeypatch.setenv("TSL_JOURNAL_PERSISTENT", "true")
    monkeypatch.setenv("LIVE_TRADING_DEMO_ENABLED", "true")
    monkeypatch.setenv("APP_CONFIG_TOKEN", "m" * 40)
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "manual-risk.sqlite3"))

    class FakeLiveClient:
        @classmethod
        def from_profile(cls, mode):
            assert mode == "demo"
            return cls()

        def read_account(self):
            return {"settings": {"currency": "USD", "trade_mode": "enabled",
                                 "account_status": "active"}}

        def read_instrument_conditions(self, instrument):
            return {"instrument": instrument, "trade_mode": "enabled",
                    "category": "forex", "point_digits": 5}

        def read_snapshot(self):
            return {"positions": [], "account_state": {"balance": "983.00",
                                                        "equity": "983.00"}}

        def read_deals(self, **kwargs):
            return {"items": [deal(41, "close", amount="-21.00", commission="-0.50")],
                    "has_more": False}

        def read_tick(self, instrument):
            raise AssertionError("daily loss gate must block before requesting an execution quote")

        def open_position(self, *args):
            raise AssertionError("daily loss gate must block before sending an order")

    monkeypatch.setattr(main, "ExnessLiveClient", FakeLiveClient)
    response = TestClient(main.app).post(
        "/exness/live/open-position?account_mode=demo",
        headers={"X-Live-Trade-Confirm": "m" * 40},
        json={"instrument": "EURUSD", "side": "buy", "volume": "0.01",
              "stop_loss_price": "1.09000", "take_profit_price": "1.12000",
              "idempotency_key": "manual-risk-block-001"},
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "daily_realized_loss_limit_reached"


def test_decimal_money_fields_reject_scientific_notation_and_whitespace():
    with pytest.raises(ValueError, match="account_balance_invalid"):
        evaluate_daily_loss([], balance="1e3", equity="1000", account_currency="USD",
                            max_loss_pct="2", now=NOW)
    with pytest.raises(ValueError, match="account_balance_invalid"):
        evaluate_daily_loss([], balance=" 1000 ", equity="1000", account_currency="USD",
                            max_loss_pct="2", now=NOW)


def test_history_pagination_rejects_non_boolean_has_more():
    class Client:
        def read_deals(self, **kwargs):
            return {"items": [], "has_more": 0}

    with pytest.raises(ValueError, match="completion_unknown"):
        fetch_today_deal_pages(Client(), NOW)


def test_exness_preflight_reports_daily_realized_loss_blocker(monkeypatch):
    import main
    from fastapi.testclient import TestClient

    monkeypatch.setenv("LIVE_AUTO_MAX_DAILY_LOSS_PCT", "2")

    class FakeReadClient:
        @classmethod
        def from_profile(cls, mode):
            assert mode == "demo"
            return cls()

        def read_account(self):
            return {"settings": {"currency": "USD", "trade_mode": "enabled",
                                 "account_status": "active"}}

        def read_instrument_conditions(self, instrument):
            return {"instrument": instrument, "trade_mode": "enabled",
                    "category": "forex", "point_digits": 5}

        def read_snapshot(self):
            return {"positions": [], "account_state": {"balance": "978.50",
                                                        "equity": "978.50"}}

        def read_limits(self):
            return {"limits": {}}

        def read_deals(self, **kwargs):
            return {"items": [deal(51, "close", amount="-21.00", commission="-0.50")],
                    "has_more": False}

    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    response = TestClient(main.app).get(
        "/exness/live/preflight",
        params={"instrument": "EURUSD", "account_mode": "demo"},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["daily_pnl_check"]["available"] is True
    assert data["daily_pnl_check"]["result"]["breached"] is True
    assert "daily_realized_loss_limit_reached" in data["readiness_blockers"]


def test_pretrade_order_builder_returns_daily_pnl_and_equity_after_clear_risk_check(
    tmp_path, monkeypatch
):
    import main
    import auto_live
    import exness_live
    from types import SimpleNamespace

    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "clear-risk.db"))
    monkeypatch.setenv("LIVE_AUTO_MAX_DAILY_LOSS_PCT", "2")
    monkeypatch.setattr(
        auto_live, "compute_levels",
        lambda *args, **kwargs: {
            "entry": "1.10000", "stop_loss": "1.09800", "take_profit": "1.10300"
        },
    )
    monkeypatch.setattr(
        auto_live, "size_position",
        lambda *args, **kwargs: {
            "volume": "0.01", "notional": "1100.00", "requested_notional": "1100.00",
            "clamped": "none", "volume_min": "0.01", "volume_max": "200",
            "volume_cap": "0.10",
        },
    )
    monkeypatch.setattr(exness_live, "validate_instrument_volume", lambda *args, **kwargs: None)
    monkeypatch.setattr(exness_live, "validate_price_precision", lambda *args, **kwargs: None)

    class Client:
        def read_account(self):
            return {"settings": {"currency": "USD", "trade_mode": "enabled",
                                 "account_status": "active"}}

        def read_snapshot(self):
            return {"positions": [], "account_state": {"balance": "1000.00",
                                                        "equity": "1000.00"}}

        def read_deals(self, **kwargs):
            return {"items": [], "has_more": False}

        def read_instrument_conditions(self, instrument):
            return {"trade_mode": "enabled", "category": "forex", "point_digits": 5}

    candles = [SimpleNamespace(open=1.1, high=1.101, low=1.099, close=1.1)]
    result = main._auto_live_prepare_order(
        Client(),
        {"instrument": "EURUSD", "direction": "BUY",
         "reference_price": 1.1, "strategy_atr": 0.01},
        candles,
        {"position_value": "1100"},
    )
    assert result["equity_snapshot"] == "1000.00"
    assert result["daily_pnl"]["breached"] is False
    assert result["daily_pnl"]["realized_pnl"] == "0"
    assert result["status"] == "pretrade_checks_passed_waiting_for_explicit_approval"


def test_history_missing_completion_flag_fails_closed():
    class Client:
        def read_deals(self, **kwargs):
            return {"items": []}

    with pytest.raises(ValueError, match="completion_unknown"):
        fetch_today_deal_pages(Client(), NOW)


def test_auto_live_start_refuses_to_arm_when_daily_loss_is_already_breached(
    tmp_path, monkeypatch
):
    import main
    import auto_live
    from fastapi.testclient import TestClient

    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "start-risk.db"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "s" * 40)
    monkeypatch.setenv("LIVE_AUTO_MAX_DAILY_LOSS_PCT", "2")
    monkeypatch.setattr(main, "_auto_live_flags", lambda mode: None)
    monkeypatch.setattr(
        main, "exness_profile_status",
        lambda: {"demo": {"configured": True}, "real": {"configured": False}},
    )

    class FakeReadClient:
        @classmethod
        def from_profile(cls, mode):
            assert mode == "demo"
            return cls()

        def read_account(self):
            return {"settings": {"currency": "USD", "trade_mode": "enabled",
                                 "account_status": "active"}}

        def read_snapshot(self):
            return {"account_state": {"balance": "978.50", "equity": "978.50"}}

        def read_deals(self, **kwargs):
            return {"items": [deal(61, "close", amount="-21.00", commission="-0.50")],
                    "has_more": False}

    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    response = TestClient(main.app).post(
        "/exness/live/auto/start",
        headers={"X-Live-Trade-Confirm": "s" * 40},
        json={"account_mode": "demo", "instrument": "EURUSD", "timeframe": "5m", "confirm": True},
    )
    assert response.status_code == 423
    assert "Daily realized-loss limit" in response.json()["detail"]
    assert auto_live.get_state()["armed"] == "0"


def test_auto_live_start_returns_daily_pnl_preflight_when_risk_is_clear(
    tmp_path, monkeypatch
):
    import main
    import auto_live
    from fastapi.testclient import TestClient

    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "start-clear.db"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "t" * 40)
    monkeypatch.setattr(main, "_auto_live_flags", lambda mode: None)
    monkeypatch.setattr(
        main, "exness_profile_status",
        lambda: {"demo": {"configured": True}, "real": {"configured": False}},
    )

    class FakeReadClient:
        @classmethod
        def from_profile(cls, mode):
            assert mode == "demo"
            return cls()

        def read_account(self):
            return {"settings": {"currency": "USD", "trade_mode": "enabled",
                                 "account_status": "active"}}

        def read_snapshot(self):
            return {"account_state": {"balance": "1000.00", "equity": "1000.00"}}

        def read_deals(self, **kwargs):
            return {"items": [], "has_more": False}

    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    response = TestClient(main.app).post(
        "/exness/live/auto/start",
        headers={"X-Live-Trade-Confirm": "t" * 40},
        json={"account_mode": "demo", "instrument": "EURUSD", "timeframe": "5m", "confirm": True},
    )
    assert response.status_code == 200, response.text
    assert response.json()["armed"] is True
    assert response.json()["daily_pnl_check"]["available"] is True
    assert response.json()["daily_pnl_check"]["result"]["breached"] is False
    auto_live.halt("test_cleanup")

def test_a_demo_candidate_above_one_hundredth_of_a_lot_passes_preparation(tmp_path, monkeypatch):
    """The automatic path carried the 0.01 default while the manual path used the demo cap.

    A demo candidate sized at 0.04 lots was therefore built, shown, and refused at the size
    gate even though 0.04 is inside the demo cap of 0.10. This pins the prepare path to the
    per-account cap: the real validate_instrument_volume runs here, nothing is stubbed.
    """
    import main
    import auto_live
    from types import SimpleNamespace

    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "prepare.db"))
    monkeypatch.delenv("LIVE_TRADING_MAX_VOLUME", raising=False)
    monkeypatch.delenv("LIVE_TRADING_MAX_VOLUME_DEMO", raising=False)
    auto_live.set_state(armed="1", halted_reason="", position_value="5000")

    monkeypatch.setattr(
        auto_live, "compute_levels",
        lambda *args, **kwargs: {"entry": "1.10000", "stop_loss": "1.09850", "take_profit": "1.10200"},
    )
    import daily_loss_guard
    monkeypatch.setattr(
        daily_loss_guard, "verify",
        lambda *args, **kwargs: {"breached": False, "max_loss_pct": 2.0, "realized_pnl": "0.00"},
    )

    class Client:
        def read_account(self):
            return {"settings": {"currency": "USD", "trade_mode": "enabled",
                                 "account_status": "active", "leverage": "200"}}

        def read_snapshot(self):
            return {"positions": [], "account_state": {"balance": "1284.55", "equity": "1284.55"}}

        def read_instrument_conditions(self, instrument):
            return {"quote_currency": "USD", "contract_size": "100000", "volume_min": "0.01",
                    "volume_max": "200", "volume_step": "0.01", "point_digits": 5,
                    "trade_mode": "enabled", "category": "forex"}

    candles = [SimpleNamespace(open=1.1, high=1.101, low=1.099, close=1.1)] * 80
    prepared = main._auto_live_prepare_order(
        Client(),
        {"instrument": "EURUSD", "direction": "BUY", "reference_price": 1.1,
         "strategy_atr": 0.001, "account_mode": "demo"},
        candles,
        {"position_value": "5000", "account_mode": "demo"},
    )
    assert float(prepared["volume"]) > 0.01, prepared
    assert float(prepared["volume"]) <= 0.10, prepared
    assert prepared["volume_cap"] in {"0.1", "0.10"}
    assert prepared["margin"], "the approval card needs a margin figure"
