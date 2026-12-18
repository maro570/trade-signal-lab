import pytest

@pytest.fixture(autouse=True)
def configured_profiles_for_universe_route_tests(monkeypatch):
    import main
    monkeypatch.setattr(main, "exness_profile_status", lambda: {
        "demo": {"configured": True}, "real": {"configured": True}
    })

from main import _auto_scan_universe, _auto_scan_pairs, _AUTO_SCAN_UNIVERSE_CACHE


class FakeExness:
    def __init__(self, instruments):
        self.instruments = instruments
        self.calls = 0

    def read_instruments(self):
        self.calls += 1
        return {"instruments": self.instruments}


def test_auto_scan_universe_normalizes_nested_exness_instruments(monkeypatch):
    # Scope is tested separately; this one is about reading Exness's field names, so the
    # trading scope is opened wide enough that the parsed symbols survive it.
    monkeypatch.setenv("LIVE_AUTO_SCAN_UNIVERSE", "full")
    monkeypatch.setenv("LIVE_AUTO_TRADING_INSTRUMENTS", "EURUSD,GBPUSD,US30,XAUUSD")
    _AUTO_SCAN_UNIVERSE_CACHE.clear()
    client = FakeExness([
        {"instrument": "eurusd"},
        {"name": "GBPUSD"},
        {"symbol": "XAUUSD"},
        {"code": "US30"},
        {"instrument": "EURUSD"},
        {"label": "ignore this"},
    ])
    assert _auto_scan_universe(client, "test-demo") == ["EURUSD", "GBPUSD", "US30", "XAUUSD"]
    assert client.calls == 1
    _auto_scan_universe(client, "test-demo")
    assert client.calls == 1
    _AUTO_SCAN_UNIVERSE_CACHE.clear()


def test_auto_scan_universe_rejects_empty_universe():
    _AUTO_SCAN_UNIVERSE_CACHE.pop("test-empty:legacy", None)
    client = FakeExness([{"display_name": "not a symbol"}])
    try:
        _auto_scan_universe(client, "test-empty")
    except ValueError as exc:
        assert "no supported instrument symbols" in str(exc)
    else:
        raise AssertionError("empty Exness universe should fail closed")
    _AUTO_SCAN_UNIVERSE_CACHE.pop("test-empty:legacy", None)


def test_account_universe_audit_marks_stock_unsupported_and_keeps_market_data_unverified(monkeypatch):
    import main
    from fastapi.testclient import TestClient

    class FakeClient:
        account_id = "123456"
        @classmethod
        def from_profile(cls, mode):
            assert mode == "demo"
            return cls()
        def read_account(self):
            return {"account_id": self.account_id}
        def read_instrument_conditions(self, symbol):
            if symbol == "AAPL":
                return {"category": "stocks", "trade_mode": "enabled",
                        "contract_size": "1", "volume_min": "0.01",
                        "volume_max": "100", "volume_step": "0.01", "point_digits": 2}
            return {"category": "forex", "trade_mode": "enabled",
                    "contract_size": "100000", "volume_min": "0.01",
                    "volume_max": "100", "volume_step": "0.01", "point_digits": 5}
        def read_candles(self, *args, **kwargs):
            raise AssertionError("Universe audit must not probe historical candles")

    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeClient)
    monkeypatch.setattr(main, "_auto_scan_universe", lambda client, mode: ["AAPL", "EURUSD"])
    main._EXNESS_UNIVERSE_AUDIT_CACHE.pop("demo:conditions", None)
    response = TestClient(main.app).get("/exness/accounts/demo/universe?refresh=true")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["instrument_count"] == 2
    by_symbol = {item["instrument"]: item for item in payload["instruments"]}
    assert by_symbol["AAPL"]["trade_supported_by_conditions"] is False
    assert by_symbol["AAPL"]["trade_reason"] == "instrument_category_not_supported_by_trader_api"
    assert by_symbol["EURUSD"]["trade_supported_by_conditions"] is True
    assert by_symbol["EURUSD"]["market_data_supported"] is None
    assert by_symbol["EURUSD"]["historical_data_supported"] is None
    assert by_symbol["AAPL"]["historical_data_supported"] is None
    assert all(item["execution_eligible"] is False for item in payload["instruments"])
    main._EXNESS_UNIVERSE_AUDIT_CACHE.pop("demo:conditions", None)


def test_account_universe_audit_stops_after_api_rate_limit(monkeypatch):
    import main
    from fastapi.testclient import TestClient

    class FakeClient:
        account_id = "654321"
        @classmethod
        def from_profile(cls, mode):
            return cls()
        def read_account(self):
            return {"account_id": self.account_id}
        def read_instrument_conditions(self, symbol):
            raise main.ExnessAPIError("Exness request failed with HTTP 429")

    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeClient)
    monkeypatch.setattr(main, "_auto_scan_universe", lambda client, mode: ["AAA", "BBB", "CCC"])
    main._EXNESS_UNIVERSE_AUDIT_CACHE.pop("real:conditions", None)
    response = TestClient(main.app).get("/exness/accounts/real/universe?refresh=true")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["rate_limited"] is True
    assert payload["audit_complete"] is False
    assert payload["universe_count"] == 3
    assert payload["instruments"][0]["trade_reason"] == "audit_deferred_api_rate_limit"
    assert payload["next_cursor"] == 0
    assert payload["instruments"][0]["category_source"] == "not_checked_rate_limit"
    assert all(item["trade_reason"] == "audit_deferred_api_rate_limit" for item in payload["instruments"])
    main._EXNESS_UNIVERSE_AUDIT_CACHE.pop("real:conditions", None)


def test_account_close_only_restricts_instrument_audit(monkeypatch):
    import main
    from fastapi.testclient import TestClient

    class FakeClient:
        account_id = "777777"
        @classmethod
        def from_profile(cls, mode):
            return cls()
        def read_account(self):
            return {"account_id": self.account_id, "settings": {
                "trade_mode": "enabled", "account_status": "close_only"
            }}
        def read_instrument_conditions(self, symbol):
            return {"category": "Forex", "trade_mode": "enabled",
                    "contract_size": "100000", "volume_min": "0.01",
                    "volume_max": "100", "volume_step": "0.01", "point_digits": 5}

    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeClient)
    monkeypatch.setattr(main, "_auto_scan_universe", lambda client, mode: ["EURUSD"])
    main._EXNESS_UNIVERSE_AUDIT_CACHE.pop("demo:conditions", None)
    response = TestClient(main.app).get("/exness/accounts/demo/universe?refresh=true")
    assert response.status_code == 200, response.text
    payload = response.json()
    item = payload["instruments"][0]
    assert payload["account_status"] == "close_only"
    assert item["trade_supported_by_conditions"] is False
    assert item["trade_reason"] == "account_status_not_active"
    assert item["execution_eligible"] is False
    main._EXNESS_UNIVERSE_AUDIT_CACHE.pop("demo:conditions", None)


def test_account_universe_audit_paginates_and_resumes(monkeypatch):
    import main
    from fastapi.testclient import TestClient

    class FakeClient:
        account_id = "888888"
        @classmethod
        def from_profile(cls, mode):
            return cls()
        def read_account(self):
            return {"account_id": self.account_id, "settings": {
                "trade_mode": "enabled", "account_status": "active"
            }}
        def read_instrument_conditions(self, symbol):
            return {"instrument": symbol, "category": "Forex", "trade_mode": "enabled",
                    "contract_size": "100000", "volume_min": "0.01",
                    "volume_max": "100", "volume_step": "0.01", "point_digits": 5}

    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeClient)
    monkeypatch.setattr(main, "_auto_scan_universe", lambda client, mode: ["EURUSD", "GBPUSD", "USDJPY"])
    main._EXNESS_UNIVERSE_AUDIT_CACHE.clear()
    client = TestClient(main.app)
    first = client.get("/exness/accounts/demo/universe?refresh=true&batch_size=2")
    assert first.status_code == 200, first.text
    p1 = first.json()
    assert p1["audit_complete"] is False
    assert p1["cursor"] == 0 and p1["next_cursor"] == 2
    assert [x["instrument"] for x in p1["instruments"]] == ["EURUSD", "GBPUSD"]
    second = client.get("/exness/accounts/demo/universe?cursor=2&batch_size=2")
    assert second.status_code == 200, second.text
    p2 = second.json()
    assert p2["audit_complete"] is True
    assert p2["next_cursor"] == 3
    assert [x["instrument"] for x in p2["instruments"]] == ["USDJPY"]
    main._EXNESS_UNIVERSE_AUDIT_CACHE.clear()


def test_universe_audit_never_probes_historical_candles(monkeypatch):
    import main
    from fastapi.testclient import TestClient

    class FakeClient:
        account_id = "999999"
        @classmethod
        def from_profile(cls, mode):
            return cls()
        def read_account(self):
            return {"account_id": self.account_id}
        def read_instrument_conditions(self, symbol):
            return {"category": "Forex", "trade_mode": "enabled",
                    "contract_size": "100000", "volume_min": "0.01",
                    "volume_max": "100", "volume_step": "0.01", "point_digits": 5}
        def read_candles(self, *args, **kwargs):
            raise AssertionError("Historical candle probing is not part of universe audit")

    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeClient)
    monkeypatch.setattr(main, "_auto_scan_universe", lambda client, mode: ["EURUSD", "GBPUSD"])
    main._EXNESS_UNIVERSE_AUDIT_CACHE.clear()
    response = TestClient(main.app).get(
        "/exness/accounts/demo/universe?refresh=true&batch_size=2"
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["audit_complete"] is True
    assert payload["rate_limited"] is False
    assert payload["next_cursor"] == 2
    assert all(item["historical_data_supported"] is None for item in payload["instruments"])
    assert all(item["execution_eligible"] is False for item in payload["instruments"])
    main._EXNESS_UNIVERSE_AUDIT_CACHE.clear()

def test_auto_scan_universe_cache_is_scoped_to_account_identity():
    class AccountClient(FakeExness):
        def __init__(self, account_id, instruments):
            super().__init__(instruments)
            self.account_id = account_id

    # Both symbols stay inside the trading scope, so this test measures the cache key
    # rather than the scope cut, which test_trading_scope covers.
    first = AccountClient("111111", ["EURUSD"])
    second = AccountClient("222222", ["USDJPY"])
    assert _auto_scan_universe(first, "same-mode") == ["EURUSD"]
    assert _auto_scan_universe(second, "same-mode") == ["USDJPY"]
    _AUTO_SCAN_UNIVERSE_CACHE.pop("same-mode:111111", None)
    _AUTO_SCAN_UNIVERSE_CACHE.pop("same-mode:222222", None)



def test_all_assets_scan_covers_each_instrument_on_every_scanned_frame(monkeypatch):
    from timeframe_catalog import scan_timeframes
    monkeypatch.delenv("LIVE_AUTO_SCAN_TIMEFRAMES", raising=False)
    pairs = _auto_scan_pairs(["EURUSD", "XAUUSD"])
    frames = scan_timeframes()
    assert pairs == [(symbol, frame) for symbol in ("EURUSD", "XAUUSD") for frame in frames]
    assert len(pairs) == 2 * 1            # two instruments, the default one frame
    assert all(frame not in {"1d", "1w", "1M"} for _, frame in pairs)


def test_one_minute_is_scanned_only_when_it_is_configured(monkeypatch):
    monkeypatch.setenv("LIVE_AUTO_SCAN_TIMEFRAMES", "1m,5m,15m,1h")
    assert _auto_scan_pairs(["EURUSD"])[0] == ("EURUSD", "1m")
