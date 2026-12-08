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
            return {"rate_limits": {"requests": 10}, "secret_field": "not-exposed"}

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
    assert "private-id" not in response.text
    assert payload["execution"] == "read_only_discovery_no_orders_sent"


def test_exness_connectivity_rejects_invalid_account_mode():
    import main

    response = TestClient(main.app).get("/exness/accounts/paper/connectivity")
    assert response.status_code == 422
