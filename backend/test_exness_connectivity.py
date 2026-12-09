from fastapi.testclient import TestClient


def test_exness_connectivity_reports_unconfigured_without_broker_calls(monkeypatch):
    import main

    monkeypatch.setattr(main, "exness_profile_status", lambda: {
        "demo": {"configured": False}, "real": {"configured": False}
    })

    response = TestClient(main.app).get("/exness/accounts/demo/connectivity")

    assert response.status_code == 200
    payload = response.json()
    assert payload["configured"] is False
    assert payload["connection_verified"] is False
    assert payload["execution"] == "read_only_discovery_no_orders_sent"


def test_exness_connectivity_discovers_and_sanitizes_account_inventory(monkeypatch):
    import main

    class FakeClient:
        account_id = "123456"

        @classmethod
        def from_profile(cls, mode):
            assert mode == "demo"
            return cls()

        def discover_access_point(self):
            return "https://demo-access-point.exness.com"

        def read_account(self):
            return {
                "account_id": self.account_id, "currency": "USD",
                "balance": "1000", "equity": "1010",
                "settings": {"trade_mode": "enabled", "account_status": "active"},
            }

        def read_limits(self):
            return {"rate_limits": {"requests": 10, "secret_field": "nested-secret"}, "secret_field": "not-exposed"}

        def read_snapshot(self):
            return {
                "balance": "1000", "positions": [{"id": "private-id"}],
                "orders": [], "secret_field": "not-exposed",
            }

        def read_instruments(self):
            return {"instruments": ["EURUSD", {"symbol": "XAUUSD"}, "bad symbol"]}

    monkeypatch.setattr(main, "exness_profile_status", lambda: {
        "demo": {"configured": True}, "real": {"configured": False}
    })
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeClient)

    response = TestClient(main.app).get("/exness/accounts/demo/connectivity")

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["connection_verified"] is True
    assert payload["status"] == "connected"
    assert payload["account_id_suffix"] == "3456"
    assert payload["account"]["balance"] == "1000"
    assert payload["snapshot"]["positions_count"] == 1
    assert "positions" not in payload["snapshot"]
    assert payload["limits"]["rate_limits"] == {"requests": 10}
    assert payload["instruments"] == ["EURUSD", "XAUUSD"]
    assert "secret_field" not in response.text
    assert "nested-secret" not in response.text
    assert "private-id" not in response.text
    assert payload["execution"] == "read_only_discovery_no_orders_sent"


def test_exness_connectivity_rejects_invalid_account_mode():
    import main

    response = TestClient(main.app).get("/exness/accounts/paper/connectivity")
    assert response.status_code == 422


def test_exness_universe_probes_all_six_timeframes_and_resumes_after_rate_limit(monkeypatch):
    import main
    from exness_api import ExnessAPIError

    class FakeClient:
        account_id = "123456"

        @classmethod
        def from_profile(cls, mode):
            return cls()

        def read_account(self):
            return {"account_id": self.account_id, "settings": {
                "trade_mode": "enabled", "account_status": "active"
            }}

        def read_instrument_conditions(self, symbol):
            return {
                "category": "forex", "trade_mode": "enabled",
                "contract_size": "100000", "volume_min": "0.01",
                "volume_max": "100", "volume_step": "0.01", "point_digits": 5,
            }

        def read_candles(self, instrument, timeframe, start, count, price_type):
            assert instrument == "EURUSD"
            assert count == 1
            return {"candles": [{"close": 1.1}]}

    monkeypatch.setattr(main, "exness_profile_status", lambda: {
        "demo": {"configured": True}, "real": {"configured": False}
    })
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeClient)
    monkeypatch.setattr(main, "_auto_scan_universe", lambda client, mode: ["EURUSD"])
    main._EXNESS_UNIVERSE_AUDIT_CACHE.clear()

    response = TestClient(main.app).get(
        "/exness/accounts/demo/universe?refresh=true&probe_historical_data=true&batch_size=1"
    )
    assert response.status_code == 200, response.text
    item = response.json()["instruments"][0]
    assert item["historical_data_supported"] is True
    assert item["historical_data_by_timeframe"] == {
        "1m": True, "5m": True, "15m": True, "30m": True, "1h": True, "4h": True,
    }


def test_exness_universe_stops_timeframe_probe_on_429_and_returns_retry_after(monkeypatch):
    import main
    from exness_api import ExnessAPIError

    class FakeClient:
        account_id = "123456"

        @classmethod
        def from_profile(cls, mode):
            return cls()

        def read_account(self):
            return {"account_id": self.account_id, "settings": {
                "trade_mode": "enabled", "account_status": "active"
            }}

        def read_instrument_conditions(self, symbol):
            return {
                "category": "forex", "trade_mode": "enabled",
                "contract_size": "100000", "volume_min": "0.01",
                "volume_max": "100", "volume_step": "0.01", "point_digits": 5,
            }

        def read_candles(self, instrument, timeframe, start, count, price_type):
            if timeframe == "M1":
                return {"candles": [{"close": 1.1}]}
            raise ExnessAPIError("Exness HTTP 429 retry_after_seconds=37")

    monkeypatch.setattr(main, "exness_profile_status", lambda: {
        "demo": {"configured": True}, "real": {"configured": False}
    })
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeClient)
    monkeypatch.setattr(main, "_auto_scan_universe", lambda client, mode: ["EURUSD"])
    main._EXNESS_UNIVERSE_AUDIT_CACHE.clear()

    response = TestClient(main.app).get(
        "/exness/accounts/demo/universe?refresh=true&probe_historical_data=true&batch_size=1"
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["rate_limited"] is True
    assert payload["retry_after_seconds"] == 37
    assert payload["audit_complete"] is False
    item = payload["instruments"][0]
    assert item["historical_data_by_timeframe"] == {"1m": True, "5m": None}
    assert item["historical_data_supported"] is None
