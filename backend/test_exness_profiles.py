import base64
import json
import pytest
import os
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization

@pytest.fixture(autouse=True)
def clean_profile_env():
    previous = os.environ.get("EXN_PROFILES_ENCRYPTED")
    os.environ.pop("EXN_PROFILES_ENCRYPTED", None)
    yield
    if previous is None:
        os.environ.pop("EXN_PROFILES_ENCRYPTED", None)
    else:
        os.environ["EXN_PROFILES_ENCRYPTED"] = previous


def private_key_hex():
    key = Ed25519PrivateKey.generate()
    seed = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return (seed + public).hex()


def test_demo_and_real_profiles_are_encrypted_and_independent(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "x" * 40)
    monkeypatch.delenv("EXN_PROFILES_ENCRYPTED", raising=False)
    monkeypatch.setenv("TSL_EXNESS_PROFILES_ENV_PATH", str(tmp_path / ".env"))
    from exness_profiles import save_profile, get_profile, profile_status
    save_profile("demo", "exnsk-demo-key", private_key_hex(), "123456", "https://gateway-test.exness.com")
    demo = get_profile("demo")
    save_profile("real", "exnsk-real-key", private_key_hex(), "987654", "https://gateway-real-test.exness.com")
    assert get_profile("demo")["account_id"] == "123456"
    assert get_profile("real")["account_id"] == "987654"
    raw = (tmp_path / ".env").read_text()
    assert "exnsk-demo-key" not in raw and "exnsk-real-key" not in raw
    assert "123456" not in raw and "987654" not in raw
    assert profile_status() == {
        "demo": {"configured": True, "account_id_suffix": "3456",
                 "gateway_valid": True, "gateway_requires_update": False},
        "real": {"configured": True, "account_id_suffix": "7654",
                 "gateway_valid": True, "gateway_requires_update": False},
    }


def test_profile_requires_valid_mode_and_encryption_token(monkeypatch):
    monkeypatch.delenv("EXN_PROFILES_ENCRYPTED", raising=False)
    from exness_profiles import save_profile
    with pytest.raises(ValueError, match="demo or real"):
        save_profile("paper", "key", "private", "1", "https://gateway-test.exness.com")
    monkeypatch.delenv("APP_CONFIG_TOKEN", raising=False)
    with pytest.raises(ValueError, match="APP_CONFIG_TOKEN"):
        save_profile("demo", "key", "private", "1", "https://gateway-test.exness.com")


def test_client_loads_selected_profile(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "y" * 40)
    monkeypatch.delenv("EXN_PROFILES_ENCRYPTED", raising=False)
    monkeypatch.setenv("TSL_EXNESS_PROFILES_ENV_PATH", str(tmp_path / ".env"))
    from exness_profiles import save_profile
    from exness_api import ExnessReadOnlyClient
    save_profile("demo", "exnsk-demo-key", private_key_hex(), "111111", "https://gateway-test.exness.com")
    save_profile("real", "exnsk-real-key", private_key_hex(), "222222", "https://gateway-real-test.exness.com")
    demo = ExnessReadOnlyClient.from_profile("demo")
    real = ExnessReadOnlyClient.from_profile("real")
    assert (demo.api_key, demo.account_id) == ("exnsk-demo-key", "111111")
    assert (real.api_key, real.account_id) == ("exnsk-real-key", "222222")
    with pytest.raises(Exception, match="demo or real"):
        ExnessReadOnlyClient.from_profile("paper")


def test_profile_configure_endpoint_saves_separate_modes(monkeypatch, tmp_path):
    import main
    from fastapi.testclient import TestClient
    monkeypatch.setenv("APP_CONFIG_TOKEN", "z" * 40)
    monkeypatch.delenv("EXN_PROFILES_ENCRYPTED", raising=False)
    monkeypatch.setenv("TSL_EXNESS_PROFILES_ENV_PATH", str(tmp_path / ".env"))
    key = private_key_hex()
    from exness_profiles import save_profile
    save_profile("demo", "exnsk-old-demo-key", key, "111111", "https://gateway-demo.exness.com")
    save_profile("real", "exnsk-old-real-key", key, "222222", "https://gateway-real.exness.com")
    client = TestClient(main.app)
    for mode, account in (("demo", "111111"), ("real", "222222")):
        response = client.post(f"/exness/accounts/{mode}/configure", headers={"X-Admin-Token": "z" * 40}, json={
            "api_key": f"exnsk-{mode}-key", "private_key": key,
            "account_id": account})
        assert response.status_code == 200, response.text
        assert response.json()["credentials_returned"] is False
    status = client.get("/exness/accounts/status").json()["profiles"]
    assert status["demo"]["configured"] and status["real"]["configured"]
    assert status["demo"]["account_id_suffix"] == "1111"
    assert status["real"]["account_id_suffix"] == "2222"


def test_profile_connection_checks_configured_account_identity(monkeypatch):
    import main
    from fastapi.testclient import TestClient
    class FakeClient:
        account_id = "123456"
        @classmethod
        def from_profile(cls, mode): return cls()
        def discover_access_point(self): return "https://ap-123.exness.com"
        def read_account(self): return {"account_id": "123456", "account_name": "Standard", "settings": {"currency": "USD", "leverage": "1:100"}}
    monkeypatch.setattr(main, "exness_profile_status", lambda: {"demo": {"configured": True}, "real": {"configured": True}})
    monkeypatch.setattr(main, "get_exness_profile", lambda mode: {"gateway": "https://gateway-demo.exness.com"})
    monkeypatch.setattr(main.ExnessReadOnlyClient, "from_profile", FakeClient.from_profile)
    response = TestClient(main.app).post("/exness/accounts/demo/test-connection")
    assert response.status_code == 200, response.text
    assert response.json()["account_id_suffix"] == "3456"
    assert response.json()["execution"] == "read_only_test_no_orders_sent"


def test_profile_configure_stops_when_saved_gateway_is_missing(monkeypatch, tmp_path):
    import main
    from fastapi.testclient import TestClient
    monkeypatch.setenv("APP_CONFIG_TOKEN", "m" * 40)
    monkeypatch.delenv("EXN_PROFILES_ENCRYPTED", raising=False)
    monkeypatch.setenv("TSL_EXNESS_PROFILES_ENV_PATH", str(tmp_path / ".env"))
    from exness_profiles import save_profile
    save_profile("demo", "exnsk-demo-key", private_key_hex(), "111111", "")
    response = TestClient(main.app).post("/exness/accounts/demo/configure",
        headers={"X-Admin-Token": "m" * 40},
        json={"api_key": "exnsk-new-demo-key", "private_key": private_key_hex(), "account_id": "111111"})
    assert response.status_code == 409
    assert response.json()["detail"] == "عنوان بوابة Exness غير محفوظ لهذا الحساب. أضِفه من إعدادات الخادم أولاً."


def test_server_gateway_setting_is_migrated_into_encrypted_profile(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "e" * 40)
    monkeypatch.delenv("EXN_PROFILES_ENCRYPTED", raising=False)
    monkeypatch.setenv("TSL_EXNESS_PROFILES_ENV_PATH", str(tmp_path / ".env"))
    monkeypatch.setenv("EXN_DEMO_DISCOVERY_BASE_URL", "https://gateway-demo.exness.com")
    from exness_profiles import save_profile, get_profile, profile_status
    save_profile("demo", "exnsk-demo-key", private_key_hex(), "111111", "")
    assert profile_status()["demo"]["gateway_valid"] is True
    assert get_profile("demo")["gateway"] == "https://gateway-demo.exness.com"
    monkeypatch.delenv("EXN_DEMO_DISCOVERY_BASE_URL")
    assert get_profile("demo")["gateway"] == "https://gateway-demo.exness.com"


def test_client_refuses_profile_without_saved_gateway(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "n" * 40)
    monkeypatch.delenv("EXN_PROFILES_ENCRYPTED", raising=False)
    monkeypatch.setenv("TSL_EXNESS_PROFILES_ENV_PATH", str(tmp_path / ".env"))
    from exness_profiles import save_profile
    from exness_api import ExnessReadOnlyClient, ExnessConfigError
    save_profile("demo", "exnsk-demo-key", private_key_hex(), "111111", "")
    with pytest.raises(ExnessConfigError, match="عنوان بوابة Exness غير محفوظ"):
        ExnessReadOnlyClient.from_profile("demo")


def test_discovered_access_point_is_persisted_in_encrypted_profile(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "p" * 40)
    monkeypatch.delenv("EXN_PROFILES_ENCRYPTED", raising=False)
    monkeypatch.setenv("TSL_EXNESS_PROFILES_ENV_PATH", str(tmp_path / ".env"))
    from exness_profiles import save_profile, get_profile
    from exness_api import ExnessReadOnlyClient
    save_profile("demo", "exnsk-demo-key", private_key_hex(), "111111", "https://gateway-demo.exness.com")
    client = ExnessReadOnlyClient.from_profile("demo")
    monkeypatch.setattr(client, "_get_json", lambda host, path: {
        "account_id": "111111", "access_point": "https://ap-111.exness.com"
    })
    assert client.discover_access_point() == "https://ap-111.exness.com"
    assert get_profile("demo")["access_point"] == "https://ap-111.exness.com"


def test_profile_connection_rejects_account_identity_mismatch(monkeypatch):
    import main
    from fastapi.testclient import TestClient
    class FakeClient:
        account_id = "123456"
        @classmethod
        def from_profile(cls, mode): return cls()
        def discover_access_point(self): return "https://ap-123.exness.com"
        def read_account(self): return {"account_id": "999999", "settings": {}}
    monkeypatch.setattr(main, "exness_profile_status", lambda: {"demo": {"configured": True}, "real": {"configured": True}})
    monkeypatch.setattr(main, "get_exness_profile", lambda mode: {"gateway": "https://gateway-demo.exness.com"})
    monkeypatch.setattr(main.ExnessReadOnlyClient, "from_profile", FakeClient.from_profile)
    response = TestClient(main.app).post("/exness/accounts/real/test-connection")
    assert response.status_code == 200
    assert response.json()["connection_verified"] is False
    assert response.json()["message"] == "تعذر الاتصال بحساب Exness الآن. تحقق من إعدادات الحساب وحاول مرة أخرى."


def test_profile_preflight_is_account_scoped_and_read_only(monkeypatch):
    import main
    from fastapi.testclient import TestClient
    class FakeClient:
        account_id = "123456"
        @classmethod
        def from_profile(cls, mode): return cls()
        def read_account(self): return {"settings": {"trade_mode": "enabled", "account_status": "active"}}
        def read_instrument_conditions(self, instrument): return {"trade_mode": "enabled", "volume_min": "0.01"}
        def read_snapshot(self): return {"positions": []}
        def read_limits(self): return {"limits": {}}
    monkeypatch.setattr(main.ExnessReadOnlyClient, "from_profile", FakeClient.from_profile)
    response = TestClient(main.app).get("/exness/accounts/demo/preflight?instrument=EURUSD")
    assert response.status_code == 200
    assert response.json()["account_mode"] == "demo"
    assert response.json()["execution"] == "read_only_preflight_no_orders_sent"


def test_live_profile_route_stays_disabled_even_when_legacy_live_flag_is_enabled(monkeypatch):
    import main
    from fastapi.testclient import TestClient
    monkeypatch.setenv("LIVE_TRADING_ENABLED", "true")
    monkeypatch.delenv("LIVE_TRADING_REAL_ENABLED", raising=False)
    monkeypatch.setenv("APP_CONFIG_TOKEN", "q" * 40)
    response = TestClient(main.app).post("/exness/live/open-position?account_mode=real",
        headers={"X-Live-Trade-Confirm": "q" * 40}, json={
            "instrument": "EURUSD", "side": "buy", "volume": "0.01",
            "stop_loss_price": "1.00000", "take_profit_price": "1.01000",
            "idempotency_key": "real-profile-test-001"})
    assert response.status_code == 423
    assert "real" in response.json()["detail"].lower()


def test_live_status_exposes_independent_demo_and_real_gates(monkeypatch):
    import main
    from fastapi.testclient import TestClient
    monkeypatch.setenv("LIVE_TRADING_ENABLED", "true")
    monkeypatch.setenv("LIVE_TRADING_DEMO_ENABLED", "true")
    monkeypatch.delenv("LIVE_TRADING_REAL_ENABLED", raising=False)
    result = TestClient(main.app).get("/exness/live/status").json()
    assert result["account_execution"] == {"demo": True, "real": False}
    assert result["automatic_execution"] is False


def test_transaction_stream_uses_selected_encrypted_profile_and_subscribes(monkeypatch):
    import json
    import websockets
    import main
    from fastapi.testclient import TestClient

    captured = {}
    journal_updates = []

    class FakeClient:
        account_id = "987654"
        access_point = None
        @classmethod
        def from_profile(cls, mode):
            captured["mode"] = mode
            return cls()
        def discover_access_point(self):
            return "https://ap-987.exness.com"
        def signed_websocket_headers(self, path):
            captured["signed_path"] = path
            return {"EXN-API-KEY": "redacted-test"}

    class FakeUpstream:
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False
        async def send(self, payload):
            captured.setdefault("subscriptions", []).append(json.loads(payload))
        def __aiter__(self):
            async def gen():
                yield json.dumps({"event_type": "trading_state_snapshot", "payload": {"positions": []}})
                yield json.dumps({"event_type": "transaction_event", "client_request_id": "demo-order-01",
                                  "operation_id": "777", "status": "success"})
            return gen()

    monkeypatch.setattr(main.ExnessReadOnlyClient, "from_profile", FakeClient.from_profile)
    monkeypatch.setattr(main, "update_request", lambda key, status, operation_id=None, detail=None:
                        journal_updates.append((key, status, operation_id, detail)))
    monkeypatch.setattr(websockets, "connect", lambda *args, **kwargs: FakeUpstream())
    with TestClient(main.app).websocket_connect("/exness/api/stream/events?account_mode=demo") as ws:
        event = json.loads(ws.receive_text())
        final_event = json.loads(ws.receive_text())
    assert captured["mode"] == "demo"
    assert captured["signed_path"] == "/v1/server-events/accounts/987654/ws/events"
    assert [item["subscribe"]["event"] for item in captured["subscriptions"]] == ["transactions", "account_state"]
    assert event["event_type"] == "trading_state_snapshot"
    assert final_event["event_type"] == "transaction_event"
    assert journal_updates == [("demo:demo-order-01", "confirmed", "777", "success")]


def test_transaction_stream_rejects_unknown_profile():
    import main
    import pytest
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with TestClient(main.app).websocket_connect("/exness/api/stream/events?account_mode=paper"):
            pass


def test_transaction_event_reconciles_only_final_correlated_status(monkeypatch):
    import main
    updates = []
    monkeypatch.setattr(main, "update_request", lambda key, status, operation_id=None, detail=None:
                        updates.append((key, status, operation_id, detail)))
    assert main._reconcile_exness_transaction_event("demo", {
        "event_type": "transaction_event", "client_request_id": "same-key",
        "operation_id": "123", "status": "success"}) is True
    assert updates == [("demo:same-key", "confirmed", "123", "success")]
    assert main._reconcile_exness_transaction_event("real", {
        "event_type": "transaction_event", "client_request_id": "same-key",
        "operation_id": "124", "status": "rejected"}) is True
    assert updates[-1][0:3] == ("real:same-key", "rejected", "124")
    assert main._reconcile_exness_transaction_event("demo", {
        "event_type": "trading_state_snapshot", "payload": {}}) is False
    assert main._reconcile_exness_transaction_event("demo", {
        "event_type": "transaction_event", "status": "success"}) is False


def test_account_snapshot_endpoint_returns_only_safe_account_summary(monkeypatch):
    import main
    from fastapi.testclient import TestClient

    class FakeSnapshotClient:
        account_id = "123456789"
        @classmethod
        def from_profile(cls, mode):
            assert mode == "real"
            return cls()
        def read_account(self):
            return {"account_name": "Pro", "settings": {"currency": "USD", "leverage": "1:1000"}}
        def read_snapshot(self):
            return {"account_state": {"balance": "1500.00", "equity": "1490.00", "used_margin": "25.00", "free_margin": "1465.00"}}

    monkeypatch.setattr(main, "exness_profile_status", lambda: {"demo": {"configured": True}, "real": {"configured": True}})
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeSnapshotClient)
    response = TestClient(main.app).get("/exness/accounts/real/snapshot")
    assert response.status_code == 200
    payload = response.json()
    assert payload["balance"] == "1500.00"
    assert payload["equity"] == "1490.00"
    assert payload["account_id_suffix"] == "6789"
    assert "api_key" not in payload and "private_key" not in payload


def test_missing_profile_snapshot_returns_unconfigured_without_broker_call(monkeypatch):
    import main
    from fastapi.testclient import TestClient

    monkeypatch.setattr(main, "exness_profile_status", lambda: {
        "demo": {"configured": True}, "real": {"configured": False}
    })

    class NoBrokerCall:
        @classmethod
        def from_profile(cls, mode):
            raise AssertionError("unconfigured profile must not call Exness")

    monkeypatch.setattr(main, "ExnessReadOnlyClient", NoBrokerCall)
    response = TestClient(main.app).get("/exness/accounts/real/snapshot")
    assert response.status_code == 200
    assert response.json()["configured"] is False
    assert response.json()["status"] == "not_configured"


def test_all_read_only_endpoints_return_not_configured_without_broker_calls(monkeypatch):
    import main
    from fastapi.testclient import TestClient

    monkeypatch.setattr(main, "exness_profile_status", lambda: {
        "demo": {"configured": True}, "real": {"configured": False}
    })

    class NoBrokerCall:
        @classmethod
        def from_profile(cls, mode):
            raise AssertionError("unconfigured profile must not contact Exness")

    monkeypatch.setattr(main, "ExnessReadOnlyClient", NoBrokerCall)
    client = TestClient(main.app)
    checks = [
        client.post("/exness/accounts/real/test-connection"),
        client.get("/exness/accounts/real/preflight?instrument=EURUSD"),
        client.get("/exness/accounts/real/deals"),
        client.get("/exness/accounts/real/universe"),
    ]
    assert all(response.status_code == 200 for response in checks)
    assert all(response.json().get("status") == "not_configured" or
               response.json().get("configured") is False for response in checks)
    assert checks[2].json()["items"] == []


def test_transaction_event_records_all_correlated_deals_from_payload_array(monkeypatch):
    import main
    fills = []
    monkeypatch.setattr(main, "update_request", lambda *a, **k: None)
    monkeypatch.setattr(main, "record_execution_fill", lambda **kwargs: fills.append(kwargs) or True)
    event = {
        "event_type": "transaction_event", "client_request_id": "open-key",
        "operation_id": "456", "status": "success",
        "event_time": "2026-11-29T15:00:00Z",
        "payload": {"deals": [
            {"deal_id": "101", "type": "open", "instrument": "EURUSD",
             "direction": "buy", "price": "1.1002", "volume": "0.01",
             "position_id": "9001"},
            {"deal_id": "102", "type": "balance", "profit": {"amount": "10"}},
            {"deal_id": "103", "type": "close", "instrument": "EURUSD",
             "direction": "sell", "price": "1.1010", "volume": "0.01",
             "position_id": "9001"},
        ]},
    }
    assert main._reconcile_exness_transaction_event("demo", event) is True
    assert [row["deal_id"] for row in fills] == ["101", "103"]
    assert all(row["account_mode"] == "demo" and row["client_request_id"] == "open-key"
               for row in fills)
    assert [row["direction"] for row in fills] == ["buy", "sell"]


def test_profiles_default_to_durable_data_dir_when_no_explicit_override(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "d" * 40)
    monkeypatch.delenv("EXN_PROFILES_ENCRYPTED", raising=False)
    monkeypatch.delenv("TSL_EXNESS_PROFILES_ENV_PATH", raising=False)
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path))
    from exness_profiles import save_profile, get_profile
    save_profile("demo", "exnsk-durable-key", private_key_hex(), "333333", "https://gateway-test.exness.com")
    durable_file = tmp_path / "exness_profiles.env"
    assert durable_file.is_file()
    assert "exnsk-durable-key" not in durable_file.read_text(encoding="utf-8")
    assert get_profile("demo")["account_id"] == "333333"


def test_dns_widget_gateway_is_valid_without_exposing_host_or_secrets(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "w" * 40)
    monkeypatch.delenv("EXN_PROFILES_ENCRYPTED", raising=False)
    monkeypatch.setenv("TSL_EXNESS_PROFILES_ENV_PATH", str(tmp_path / ".env"))
    from exness_profiles import save_profile, profile_status
    save_profile("demo", "exnsk-private-test", private_key_hex(), "123456",
                 "https://api.exness.com")
    status = profile_status()["demo"]
    assert status["configured"] is True
    assert status["gateway_valid"] is True
    assert status["gateway_requires_update"] is False
    assert "gateway" not in status
    assert "api_key" not in status


def test_profile_configure_ignores_client_gateway_and_requires_server_value(monkeypatch, tmp_path):
    import main
    from fastapi.testclient import TestClient
    monkeypatch.setenv("APP_CONFIG_TOKEN", "v" * 40)
    monkeypatch.delenv("EXN_PROFILES_ENCRYPTED", raising=False)
    monkeypatch.delenv("EXN_DEMO_DISCOVERY_BASE_URL", raising=False)
    monkeypatch.setenv("TSL_EXNESS_PROFILES_ENV_PATH", str(tmp_path / ".env"))
    response = TestClient(main.app).post(
        "/exness/accounts/demo/configure",
        headers={"X-Admin-Token": "v" * 40},
        json={
            "api_key": "exnsk-test-key",
            "private_key": private_key_hex(),
            "account_id": "123456",
            "gateway": "https://api.exness.com",
        },
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "عنوان بوابة Exness غير محفوظ لهذا الحساب. أضِفه من إعدادات الخادم أولاً."
    assert not (tmp_path / ".env").exists()

def test_gateway_is_not_exposed_through_mobile_api():
    import main
    from fastapi.testclient import TestClient
    response = TestClient(main.app).get("/exness/accounts/demo/gateway",
        headers={"X-Admin-Token": "g" * 40})
    assert response.status_code == 404



def test_dedicated_key_rotation_keeps_legacy_encrypted_account_files_readable(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_EXNESS_PROFILE_DIR", str(tmp_path / "profiles"))
    monkeypatch.setenv("TSL_EXNESS_PROFILES_ENV_PATH", str(tmp_path / "profiles.env"))
    monkeypatch.delenv("TSL_DATA_DIR", raising=False)
    monkeypatch.delenv("EXN_PROFILES_ENCRYPTED", raising=False)
    old_key = "legacy-master-key-" + "o" * 40
    new_key = "dedicated-master-key-" + "n" * 40
    monkeypatch.setenv("APP_CONFIG_TOKEN", old_key)
    monkeypatch.delenv("TSL_EXNESS_CREDENTIALS_KEY", raising=False)

    from exness_profiles import save_profile, get_profile
    save_profile("demo", "demo-api", "demo-private", "100001", "https://api.exness.com")
    save_profile("real", "real-api", "real-private", "200002", "https://api.exness.com")

    monkeypatch.setenv("TSL_EXNESS_CREDENTIALS_KEY", new_key)
    assert get_profile("demo")["api_key"] == "demo-api"
    assert get_profile("real")["api_key"] == "real-api"

    # The next legitimate save re-encrypts both account files with the dedicated key.
    save_profile("demo", "demo-api-new", "demo-private-new", "100001", "https://api.exness.com")
    assert get_profile("demo")["api_key"] == "demo-api-new"
    assert get_profile("real")["api_key"] == "real-api"

    monkeypatch.delenv("APP_CONFIG_TOKEN")
    assert get_profile("demo")["api_key"] == "demo-api-new"
    assert get_profile("real")["api_key"] == "real-api"


def test_wrong_new_encryption_key_never_overwrites_existing_profile(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_EXNESS_PROFILE_DIR", str(tmp_path / "profiles"))
    monkeypatch.setenv("TSL_EXNESS_PROFILES_ENV_PATH", str(tmp_path / "profiles.env"))
    monkeypatch.delenv("TSL_DATA_DIR", raising=False)
    monkeypatch.delenv("EXN_PROFILES_ENCRYPTED", raising=False)
    monkeypatch.setenv("APP_CONFIG_TOKEN", "legacy-key-" + "x" * 40)

    from exness_profiles import save_profile, get_profile, _profile_path
    save_profile("demo", "demo-api", "demo-private", "100001", "https://api.exness.com")
    demo_path = _profile_path("demo")
    before = demo_path.read_bytes()

    monkeypatch.setenv("TSL_EXNESS_CREDENTIALS_KEY", "different-key-" + "y" * 40)
    monkeypatch.delenv("APP_CONFIG_TOKEN")
    with pytest.raises(ValueError, match="cannot be decrypted"):
        get_profile("demo")
    assert demo_path.read_bytes() == before


@pytest.mark.parametrize("account_mode", ["demo", "real"])
def test_account_snapshot_derives_free_margin_for_each_profile(monkeypatch, account_mode):
    import main
    from fastapi.testclient import TestClient

    class FakeSnapshotClient:
        account_id = "test-account"
        @classmethod
        def from_profile(cls, mode):
            assert mode == account_mode
            return cls()
        def read_account(self):
            return {"account_name": account_mode.title(), "settings": {"currency": "USD"}}
        def read_snapshot(self):
            return {"account_state": {
                "balance": "500.00", "equity": "499.96", "used_margin": "12.50"
            }, "positions": []}

    monkeypatch.setattr(main, "exness_profile_status", lambda: {
        "demo": {"configured": True}, "real": {"configured": True}
    })
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeSnapshotClient)
    response = TestClient(main.app).get(f"/exness/accounts/{account_mode}/snapshot")

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["free_margin"] == "487.46"
    assert payload["read_only"] is True
