import base64
import json

import pytest
from app_version import API_VERSION
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from exness_api import (
    ExnessAPIError,
    ExnessConfigError,
    ExnessReadOnlyClient,
    _load_private_key,
    _server_clock_skew_seconds,
    signed_get_headers,
)


def b64d(value):
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def test_signed_get_headers_match_official_exness_vector_exactly():
    # Official Exness docs use the RFC 8032 public test key; never a live credential.
    private_hex = "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
    key = _load_private_key(private_hex)
    path = "/v1/trading/access-point?account_id=123456"
    headers = signed_get_headers("exnsk-synthetic-example", key, path, 1773656070123)
    payload = b64d(headers["EXN-DATA"])
    signature = b64d(headers["EXN-SIGN"])
    key.public_key().verify(signature, payload)
    data = json.loads(payload)
    assert payload.decode("utf-8") == (
        '{"api_key":"exnsk-synthetic-example","idempotency_key":"","timestamp":1773656070123,'
        '"sign_version":1,"method":"GET","path":"/v1/trading/access-point?account_id=123456",'
        '"body_hash":"47DEQpj8HBSa-_TImW-5JCeuQeRkm5NMpJWZG3hSuFU"}'
    )
    assert headers["EXN-DATA"] == (
        "eyJhcGlfa2V5IjoiZXhuc2stc3ludGhldGljLWV4YW1wbGUiLCJpZGVtcG90ZW5jeV9rZXkiOiIiLCJ0aW1lc3RhbXAiOjE3NzM2NTYwNzAxMjMs"
        "InNpZ25fdmVyc2lvbiI6MSwibWV0aG9kIjoiR0VUIiwicGF0aCI6Ii92MS90cmFkaW5nL2FjY2Vzcy1wb2ludD9hY2NvdW50X2lkPTEyMzQ1NiIs"
        "ImJvZHlfaGFzaCI6IjQ3REVRcGo4SEJTYS1fVEltVy01SkNldVFlUmttNU5NcEpXWkczaFN1RlUifQ"
    )
    assert headers["EXN-SIGN"] == (
        "l-H_Acia8YoTjKFMg-3fon3NOEX8TalNVA7c01DQ9dHb7pVBJC4y06qC-DbpETzh1KToiOprqEV6uzN3t69ICQ"
    )
    assert headers["EXN-API-KEY"] == data["api_key"]
    assert headers["EXN-TIMESTAMP"] == str(data["timestamp"])
    assert headers["EXN-SIGN-VERSION"] == str(data["sign_version"])
    assert headers["EXN-IDEMPOTENCY-KEY"] == data["idempotency_key"]
    assert data["path"] == path
    assert data["method"] == "GET"
    assert data["body_hash"] == "47DEQpj8HBSa-_TImW-5JCeuQeRkm5NMpJWZG3hSuFU"


def test_exness_generated_private_key_accepts_wrapped_hex_without_changing_key():
    private_hex = "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
    wrapped = private_hex[:64] + "\n" + private_hex[64:]
    compact_key = _load_private_key(private_hex)
    wrapped_key = _load_private_key(wrapped)
    assert compact_key.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    ) == wrapped_key.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )


def test_signature_rejection_clock_skew_diagnostic_uses_server_date_header():
    timestamp_ms = 1797336000000  # 2026-12-15 12:00:00 UTC
    assert _server_clock_skew_seconds(
        timestamp_ms, "Tue, 15 Dec 2026 12:00:15 GMT"
    ) == 15
    assert _server_clock_skew_seconds(timestamp_ms, None) is None
    assert _server_clock_skew_seconds(timestamp_ms, "not-a-date") is None


def test_generated_key_hex_validates_public_half():
    key = Ed25519PrivateKey.generate()
    from cryptography.hazmat.primitives import serialization
    seed = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    loaded = _load_private_key((seed + pub).hex())
    assert loaded.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw) == pub


def test_rejects_mismatched_private_key_public_half():
    with pytest.raises(ExnessConfigError):
        _load_private_key("00" * 64)


def test_client_requires_valid_uint64_account_id():
    key = Ed25519PrivateKey.generate()
    from cryptography.hazmat.primitives import serialization
    seed = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    key_hex = (seed + pub).hex()
    with pytest.raises(ExnessConfigError):
        ExnessReadOnlyClient("key", key_hex, "0", "https://gateway-test.exness.com")
    with pytest.raises(ExnessConfigError):
        ExnessReadOnlyClient("key", key_hex, str(2**64), "https://gateway-test.exness.com")


def test_rejects_non_https_gateway():
    key = Ed25519PrivateKey.generate()
    from cryptography.hazmat.primitives import serialization
    seed = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    with pytest.raises(ExnessConfigError):
        ExnessReadOnlyClient("key", (seed + pub).hex(), "123", "http://api.exness.com")


def test_api_status_never_claims_connection_without_credentials(monkeypatch):
    from exness_api import configuration_status
    for name in ("EXN_API_KEY", "EXN_PRIVATE_KEY", "EXN_ACCOUNT_ID", "EXN_DISCOVERY_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    status = configuration_status()
    assert status["configured"] is False
    assert status["connection_verified"] is False
    assert status["execution"] == "disabled"


def test_read_only_client_has_no_order_mutation_methods():
    assert not hasattr(ExnessReadOnlyClient, "place_order")
    assert not hasattr(ExnessReadOnlyClient, "modify_order")
    assert not hasattr(ExnessReadOnlyClient, "cancel_order")


def test_exness_test_connection_route_is_read_only(monkeypatch):
    import main

    class FakeClient:
        def __init__(self):
            pass

        @classmethod
        def from_env(cls):
            return cls()

        def discover_access_point(self):
            return "https://ap-test.exness.com"

        def read_account(self):
            return {"balance": "500.00", "currency": "USD"}

    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeClient)
    from fastapi.testclient import TestClient
    response = TestClient(main.app).post("/exness/api/test-connection")
    assert response.status_code == 200
    result = response.json()
    assert result["connection_verified"] is True
    assert result["account_read_succeeded"] is True
    assert result["execution"] == "disabled"


def _test_client():
    key = Ed25519PrivateKey.generate()
    from cryptography.hazmat.primitives import serialization
    seed = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return ExnessReadOnlyClient("synthetic-key", (seed + pub).hex(), "123456", "https://gateway-test.exness.com")


def test_read_candles_builds_signed_exact_query(monkeypatch):
    client = _test_client()
    client.access_point = "https://ap-test.exness.com"
    captured = {}
    def fake_get(host, path):
        captured["host"], captured["path"] = host, path
        return {"candles": [{"time": "2026-01-01T00:00:00Z", "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volume": 10}]}
    monkeypatch.setattr(client, "_get_json", fake_get)
    monkeypatch.setattr(client, "read_limits", lambda: {"limits": {"rest": {"methods": [
        {"http_method": "GET", "path": "/v1/market-data/accounts/:account_id/candles",
         "limits": {"max_candles_per_request": 512}}
    ]}}})
    result = client.read_candles("EURUSD", "M5", "2026-01-01T00:00:00Z", 100, "bid")
    assert result["candles"][0]["close"] == 1.5
    assert captured["host"] == "https://ap-test.exness.com"
    assert captured["path"].startswith("/v1/market-data/accounts/123456/candles?")
    assert "instrument=EURUSD" in captured["path"]
    assert "timeframe=M5" in captured["path"]


def test_read_candles_rejects_invalid_parameters():
    client = _test_client()
    with pytest.raises(ExnessConfigError):
        client.read_candles("EURUSD/EVIL", "M5", "2026-01-01T00:00:00Z")
    with pytest.raises(ExnessConfigError):
        client.read_candles("EURUSD", "BAD", "2026-01-01T00:00:00Z")
    with pytest.raises(ExnessConfigError):
        client.read_candles("EURUSD", "M5", "2026-01-01T00:00:00Z", 0)


def test_websocket_handshake_uses_signed_get_path():
    client = _test_client()
    path = f"/v1/server-events/accounts/{client.account_id}/ws/ticks"
    headers = client.signed_websocket_headers(path)
    payload = json.loads(b64d(headers["EXN-DATA"]))
    assert payload["method"] == "GET"
    assert payload["path"] == path
    assert headers["EXN-IDEMPOTENCY-KEY"] == ""


def test_exness_api_analyze_feeds_historical_candles_into_engine(monkeypatch):
    import main
    from fastapi.testclient import TestClient

    captured = {}
    class FakeClient:
        @classmethod
        def from_env(cls):
            return cls()
        def read_candles(self, instrument, timeframe, start, count, price_type):
            captured.update(instrument=instrument, timeframe=timeframe, count=count, price_type=price_type)
            base = 1.10
            candles = []
            from datetime import datetime, timedelta, timezone
            start_time = datetime(2026, 1, 1, tzinfo=timezone.utc)
            for i in range(100):
                close = base + i * 0.0001
                stamp = (start_time + timedelta(minutes=5 * i)).isoformat().replace("+00:00", "Z")
                candles.append({"time": stamp,
                                "open": close - 0.00005, "high": close + 0.0001,
                                "low": close - 0.0001, "close": close, "volume": 10})
            return {"candles": candles}

    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeClient)
    response = TestClient(main.app).get("/exness/api/analyze", params={
        "instrument": "EURUSD", "timeframe": "5m", "start": "2026-01-01T00:00:00Z",
        "count": 100, "price_type": "bid"})
    assert response.status_code == 200, response.text
    data = response.json()
    assert captured == {"instrument": "EURUSD", "timeframe": "M5", "count": 100, "price_type": "bid"}
    assert data["symbol"] == "EURUSD"
    assert data["candles_received"] == 100
    assert data["data_source"] == "Exness Trader API historical candles"
    assert data["is_live_data"] is False
    assert data["direction"] == "WAIT"
    assert data["analysis_blocked_by_data_quality"] is True
    assert data["data_quality"]["freshness_status"] == "stale"
    assert data["data_is_historical"] is True
    assert data["execution"] == "disabled"


def test_exness_candle_client_accepts_only_the_six_selected_intraday_frames(monkeypatch):
    from exness_api import ExnessReadOnlyClient, ExnessConfigError
    client = object.__new__(ExnessReadOnlyClient)
    client.access_point = "https://gateway-test.exness.com"
    client.account_id = "123"
    client._state_key = ("gateway-test.exness.com", "123", "timeframe-test")
    client._get_json = lambda host, path: {"candles": []}
    client.read_limits = lambda: {"limits": {"rest": {"methods": [
        {"http_method": "GET", "path": "/v1/market-data/accounts/:account_id/candles",
         "limits": {"max_candles_per_request": 1000}}
    ]}}}
    for frame in ("M1", "M5", "M15", "H1"):
        client.read_candles("EURUSD", frame, "2026-01-01T00:00:00Z", 60, "bid")
    for frame in ("D1", "W1", "MN", "M3", "H2"):
        try:
            client.read_candles("EURUSD", frame, "2026-01-01T00:00:00Z", 60, "bid")
        except ExnessConfigError:
            pass
        else:
            raise AssertionError("unsupported Exness timeframe must be rejected")


def test_exness_api_analyze_rejects_unsupported_timeframe_and_short_history():
    import main
    from fastapi.testclient import TestClient
    client = TestClient(main.app)
    base = {"instrument": "EURUSD", "start": "2026-01-01T00:00:00Z"}
    assert client.get("/exness/api/analyze", params={**base, "timeframe": "2m"}).status_code == 422
    assert client.get("/exness/api/analyze", params={**base, "timeframe": "1m", "count": 20}).status_code == 422


def test_exness_credentials_configure_requires_admin_token(monkeypatch):
    import main
    from fastapi.testclient import TestClient
    monkeypatch.setenv("APP_CONFIG_TOKEN", "a" * 40)
    monkeypatch.setattr(main, "_persist_exness_credentials", lambda *args: None)
    payload = {"api_key": "exnsk-synthetic-key", "private_key": "bad", "account_id": "123456",
               "gateway": "https://gateway-test.exness.com"}
    client = TestClient(main.app)
    assert client.post("/exness/api/configure", json=payload,
                       headers={"X-Admin-Token": "wrong"}).status_code == 403


def test_exness_credentials_configure_validates_key_without_echoing_secret(monkeypatch):
    import main
    from fastapi.testclient import TestClient
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    key = Ed25519PrivateKey.generate()
    seed = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                             serialization.NoEncryption())
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    private_hex = (seed + pub).hex()
    captured = {}
    monkeypatch.setenv("APP_CONFIG_TOKEN", "b" * 40)
    monkeypatch.setenv("EXN_DISCOVERY_BASE_URL", "https://gateway-test.exness.com")
    monkeypatch.setattr(main, "_persist_exness_credentials", lambda *args: captured.update(values=args))
    payload = {"api_key": "exnsk-synthetic-key", "private_key": private_hex, "account_id": "123456"}
    response = TestClient(main.app).post("/exness/api/configure", json=payload,
                                         headers={"X-Admin-Token": "b" * 40})
    assert response.status_code == 200, response.text
    assert response.json()["credentials_returned"] is False
    assert private_hex not in response.text
    assert captured["values"] == ("exnsk-synthetic-key", private_hex, "123456", "https://gateway-test.exness.com")


def test_exness_credentials_configure_requires_server_gateway(monkeypatch):
    import main
    from fastapi.testclient import TestClient
    monkeypatch.setenv("APP_CONFIG_TOKEN", "c" * 40)
    monkeypatch.delenv("EXN_DISCOVERY_BASE_URL", raising=False)
    payload = {"api_key": "exnsk-synthetic-key", "private_key": "not-used", "account_id": "123456",
               "gateway": "https://api.exness.com"}
    response = TestClient(main.app).post("/exness/api/configure", json=payload,
                                         headers={"X-Admin-Token": "c" * 40})
    assert response.status_code == 409
    assert response.json()["detail"] == "gateway_missing"


def test_exness_client_loads_base64_private_key_from_environment(monkeypatch):
    import base64
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    key = Ed25519PrivateKey.generate()
    seed = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                             serialization.NoEncryption())
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    private_hex = (seed + pub).hex()
    monkeypatch.setenv("EXN_API_KEY", "synthetic-key")
    monkeypatch.setenv("EXN_PRIVATE_KEY_B64", base64.b64encode(private_hex.encode()).decode())
    monkeypatch.delenv("EXN_PRIVATE_KEY", raising=False)
    monkeypatch.setenv("EXN_ACCOUNT_ID", "123456")
    monkeypatch.setenv("EXN_DISCOVERY_BASE_URL", "https://gateway-test.exness.com")
    client = ExnessReadOnlyClient.from_env()
    assert client.account_id == "123456"


def test_encrypted_exness_credentials_are_decrypted_from_backend_environment(monkeypatch):
    import base64, hashlib
    from cryptography.fernet import Fernet
    from exness_api import ExnessReadOnlyClient
    master = "c" * 48
    key = Ed25519PrivateKey.generate()
    from cryptography.hazmat.primitives import serialization
    seed = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                             serialization.NoEncryption())
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    private_hex = (seed + pub).hex()
    clear = json.dumps({"api_key": "encrypted-test-key", "private_key": private_hex,
                        "account_id": "123456", "gateway": "https://gateway-test.exness.com"}).encode()
    fkey = base64.urlsafe_b64encode(hashlib.sha256(master.encode()).digest())
    encrypted = Fernet(fkey).encrypt(clear).decode()
    monkeypatch.setenv("APP_CONFIG_TOKEN", master)
    monkeypatch.setenv("EXN_CREDENTIALS_ENCRYPTED", encrypted)
    for name in ("EXN_API_KEY", "EXN_PRIVATE_KEY", "EXN_PRIVATE_KEY_B64", "EXN_ACCOUNT_ID", "EXN_DISCOVERY_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    client = ExnessReadOnlyClient.from_env()
    assert client.api_key == "encrypted-test-key"
    assert client.account_id == "123456"


def test_encrypted_exness_credentials_prefer_dedicated_key(monkeypatch):
    import base64
    import hashlib
    from cryptography.fernet import Fernet
    dedicated = "dedicated-exness-key-" + "n" * 40
    legacy = "legacy-app-config-key-" + "o" * 40
    key = Ed25519PrivateKey.generate()
    from cryptography.hazmat.primitives import serialization
    seed = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                             serialization.NoEncryption())
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    private_hex = (seed + pub).hex()
    clear = json.dumps({"api_key": "dedicated-key-test", "private_key": private_hex,
                        "account_id": "654321", "gateway": "https://gateway-test.exness.com"}).encode()
    fkey = base64.urlsafe_b64encode(hashlib.sha256(dedicated.encode()).digest())
    encrypted = Fernet(fkey).encrypt(clear).decode()
    monkeypatch.setenv("TSL_EXNESS_CREDENTIALS_KEY", dedicated)
    monkeypatch.setenv("APP_CONFIG_TOKEN", legacy)
    monkeypatch.setenv("EXN_CREDENTIALS_ENCRYPTED", encrypted)
    for name in ("EXN_API_KEY", "EXN_PRIVATE_KEY", "EXN_PRIVATE_KEY_B64", "EXN_ACCOUNT_ID", "EXN_DISCOVERY_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    client = ExnessReadOnlyClient.from_env()
    assert client.api_key == "dedicated-key-test"
    assert client.account_id == "654321"


def test_extended_read_endpoints_use_exact_account_paths(monkeypatch):
    client = _test_client()
    client.access_point = "https://ap-test.exness.com"
    paths = []
    monkeypatch.setattr(client, "_get_json", lambda host, path: paths.append(path) or {"ok": True})
    assert client.read_instrument_conditions("EURUSD") == {"ok": True}
    assert client.read_snapshot() == {"ok": True}
    assert client.read_limits() == {"ok": True}
    assert client.read_operation_status("123456") == {"ok": True}
    assert paths == [
        "/v1/configuration/accounts/123456/instruments/EURUSD/conditions",
        "/v1/trading/accounts/123456/snapshot",
        "/v1/configuration/accounts/123456/limits",
        "/v1/trading/accounts/123456/operations/123456",
    ]


def test_operation_status_rejects_non_numeric_id():
    client = _test_client()
    with pytest.raises(ExnessConfigError):
        client.read_operation_status("12/evil")


def test_read_deals_builds_account_scoped_signed_history_path(monkeypatch):
    client = _test_client()
    client.access_point = "https://ap-test.exness.com"
    captured = {}
    def fake_get(host, path):
        captured["host"], captured["path"] = host, path
        return {
            "items": [{
                "event_time": "2026-01-02T12:00:00Z",
                "deal": {
                    "deal_id": "123", "type": "close", "direction": "buy",
                    "instrument": "EURUSD", "volume": "0.01",
                    "profit": {"amount": "1.25", "currency": "USD"},
                    "commission": "0.02"
                }
            }],
            "next_cursor": "opaque-next-cursor",
            "has_more": True
        }
    monkeypatch.setattr(client, "_get_json", fake_get)
    result = client.read_deals(
        from_time="2026-01-01T00:00:00Z",
        to_time="2026-01-03T00:00:00Z",
        limit=50,
        instrument="EURUSD"
    )
    assert result["items"][0]["deal"]["profit"]["amount"] == "1.25"
    assert captured["host"] == "https://ap-test.exness.com"
    assert captured["path"].startswith("/v1/history/accounts/123456/deals?")
    assert "from=" in captured["path"]
    assert "to=" in captured["path"]
    assert "limit=50" in captured["path"]
    assert "instrument=EURUSD" in captured["path"]


def test_read_deals_cursor_request_contains_only_cursor_and_limit(monkeypatch):
    client = _test_client()
    client.access_point = "https://ap-test.exness.com"
    captured = {}
    monkeypatch.setattr(
        client, "_get_json",
        lambda host, path: captured.update(host=host, path=path) or {"items": [], "has_more": False}
    )
    client.read_deals(cursor="opaque/cursor+value", limit=25)
    from urllib.parse import urlsplit, parse_qs
    query = parse_qs(urlsplit(captured["path"]).query)
    assert set(query) == {"cursor", "limit"}
    assert query["cursor"] == ["opaque/cursor+value"]
    assert query["limit"] == ["25"]


def test_read_deals_rejects_invalid_dates_and_cursor_filters():
    client = _test_client()
    with pytest.raises(ExnessConfigError):
        client.read_deals(from_time="2026-01-01T00:00:00")
    with pytest.raises(ExnessConfigError):
        client.read_deals(from_time="2026-01-02T00:00:00Z", to_time="2026-01-01T00:00:00Z")
    with pytest.raises(ExnessConfigError):
        client.read_deals(cursor="opaque", from_time="2026-01-01T00:00:00Z")
    with pytest.raises(ExnessConfigError):
        client.read_deals(from_time="2026-01-01T00:00:00Z", limit=201)


def test_exness_account_deals_route_is_profile_scoped_and_read_only(monkeypatch):
    import main
    from fastapi.testclient import TestClient

    class FakeClient:
        account_id = "123456"

        @classmethod
        def from_profile(cls, mode):
            assert mode == "demo"
            return cls()

        def read_account(self):
            return {"account_id": "123456"}

        def read_limits(self):
            return {"limits": {"rest": {"methods": [{
                "api_operation_id": "getDealsHistory",
                "limits": {"history_age_days": 365, "history_range_days": 365}
            }]}}}

        def read_deals(self, **kwargs):
            assert kwargs["limit"] == 30
            assert kwargs["from_time"] == "2026-01-01T00:00:00Z"
            return {
                "items": [{
                    "event_time": "2026-01-02T12:00:00Z",
                    "deal": {"type": "close", "instrument": "EURUSD",
                             "profit": {"amount": "2.10", "currency": "USD"}}
                }],
                "next_cursor": None,
                "has_more": False
            }

    monkeypatch.setattr(main, "exness_profile_status", lambda: {"demo": {"configured": True}, "real": {"configured": True}})
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeClient)
    response = TestClient(main.app).get(
        "/exness/accounts/demo/deals",
        params={"from_time": "2026-01-01T00:00:00Z", "limit": 30}
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["account_mode"] == "demo"
    assert payload["execution"] == "read_only_history_no_orders_sent"
    assert payload["items"][0]["deal"]["profit"]["amount"] == "2.10"


def test_exness_account_deals_defaults_to_recent_window_and_accepts_empty_demo_history(monkeypatch):
    import main
    # Keep this test independent from cached limits populated by earlier account tests.
    main._EXNESS_DEALS_HISTORY_LIMIT_CACHE.pop("123456", None)
    from datetime import datetime, timedelta, timezone
    from fastapi.testclient import TestClient

    class FakeClient:
        account_id = "123456"

        @classmethod
        def from_profile(cls, mode):
            assert mode == "demo"
            return cls()

        def read_account(self):
            return {"account_id": "123456"}

        def read_limits(self):
            return {"limits": {"rest": {"methods": [{
                "api_operation_id": "getDealsHistory",
                "limits": {"history_age_days": 30, "history_range_days": 30}
            }]}}}

        def read_deals(self, **kwargs):
            start = datetime.fromisoformat(kwargs["from_time"].replace("Z", "+00:00"))
            age = datetime.now(timezone.utc) - start
            assert timedelta(days=29) <= age <= timedelta(days=31)
            assert kwargs["cursor"] is None
            return {"items": [], "next_cursor": None, "has_more": False}

    monkeypatch.setattr(main, "exness_profile_status",
                        lambda: {"demo": {"configured": True}, "real": {"configured": True}})
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeClient)
    response = TestClient(main.app).get("/exness/accounts/demo/deals")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["items"] == []
    assert payload["has_more"] is False
    assert payload["range"]["clamped_to_exness_limits"] is True
    assert payload["range"]["history_age_days"] == 30
    assert payload["range"]["history_range_days"] == 30
    assert payload["range"]["safety_margin_seconds"] == 300
    assert payload["execution"] == "read_only_history_no_orders_sent"
    assert payload["demo_learning_sync"]["closed_deals_observed"] == 0
    assert payload["demo_learning_sync"]["outcomes_imported"] == 0


def test_exness_account_deals_rejects_profile_identity_mismatch(monkeypatch):
    import main
    from fastapi.testclient import TestClient

    class FakeClient:
        account_id = "123456"

        @classmethod
        def from_profile(cls, mode):
            return cls()

        def read_account(self):
            return {"account_id": "999999"}

    monkeypatch.setattr(main, "exness_profile_status", lambda: {"demo": {"configured": True}, "real": {"configured": True}})
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeClient)
    response = TestClient(main.app).get(
        "/exness/accounts/real/deals",
        params={"from_time": "2026-01-01T00:00:00Z"}
    )
    assert response.status_code == 409


def test_upstream_5xx_error_reports_sanitized_route_without_account_id(monkeypatch):
    client = _test_client()
    class FakeResponse:
        status_code = 502
        is_redirect = False
        headers = {}
    class FakeHttpxClient:
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def get(self, url, headers):
            return FakeResponse()
    monkeypatch.setattr("exness_api.httpx.Client", FakeHttpxClient)
    with pytest.raises(ExnessAPIError) as exc:
        client._get_json("https://ap-test.exness.com",
                         "/v1/history/accounts/123456/deals?limit=10")
    message = str(exc.value)
    assert "upstream HTTP 502" in message
    assert "ap-test.exness.com" in message
    assert "/accounts/<account>/deals" in message
    assert "123456" not in message


def test_upstream_5xx_error_keeps_only_safe_broker_metadata(monkeypatch):
    client = _test_client()
    class FakeResponse:
        status_code = 502
        is_redirect = False
        headers = {
            "content-type": "application/json; charset=utf-8",
            "x-request-id": "req-safe-123",
        }
        def json(self):
            return {
                "code": 2,
                "error_message": "SYSTEM_TEMPORARY_UNAVAILABLE",
                "message": "must-not-be-recorded",
                "api_key": "must-not-be-recorded",
            }
    class FakeHttpxClient:
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def get(self, url, headers): return FakeResponse()
    monkeypatch.setattr("exness_api.httpx.Client", FakeHttpxClient)
    monkeypatch.setattr("exness_api.time.sleep", lambda *_: None)
    with pytest.raises(ExnessAPIError) as exc:
        client._get_json(client.gateway, "/v1/history/accounts/123456/deals?from=2026-01-01T00%3A00%3A00Z")
    message = str(exc.value)
    assert "broker_code=2" in message
    assert "broker_error=SYSTEM_TEMPORARY_UNAVAILABLE" in message
    assert "request_id=req-safe-123" in message
    assert "must-not-be-recorded" not in message
    assert "123456" not in message


def test_retry_generates_a_fresh_signature_for_each_signed_request(monkeypatch):
    import exness_api

    client = _test_client()
    requests = []
    responses = []
    class FakeResponse:
        is_redirect = False
        headers = {}
        def __init__(self, status_code):
            self.status_code = status_code
        def json(self):
            return {"ok": True}
    responses.extend([FakeResponse(502), FakeResponse(200)])
    class FakeHttpxClient:
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def get(self, url, headers):
            requests.append(dict(headers))
            return responses.pop(0)
    monkeypatch.setattr(exness_api.httpx, "Client", FakeHttpxClient)
    monkeypatch.setattr(exness_api.time, "sleep", lambda *_: None)
    signatures = iter([{"EXN-TIMESTAMP": "100"}, {"EXN-TIMESTAMP": "200"}])
    monkeypatch.setattr(exness_api, "signed_get_headers", lambda *args: next(signatures))

    result = client._get_json(client.gateway, "/v1/history/accounts/123456/deals?limit=10")
    assert result == {"ok": True}
    assert [item["EXN-TIMESTAMP"] for item in requests] == ["100", "200"]
    assert all(item["User-Agent"].startswith("TradeSignalLab/") for item in requests)
    assert all(item["Accept"] == "application/json" for item in requests)


def test_read_orders_builds_account_scoped_signed_history_path(monkeypatch):
    client = _test_client()
    client.access_point = "https://ap-test.exness.com"
    captured = {}
    def fake_get(host, path):
        captured["host"], captured["path"] = host, path
        return {"items": [{"event_time": "2026-01-02T12:00:00Z", "order": {
            "order_id": "456", "position_id": "789", "order_type": "market",
            "state": "filled", "direction": "buy", "instrument": "EURUSD",
            "price": "1.10000", "volume": "0.01",
            "create_time": "2026-01-02T11:59:00Z"}}],
            "next_cursor": "orders-next", "has_more": True}
    monkeypatch.setattr(client, "_get_json", fake_get)
    result = client.read_orders(from_time="2026-01-01T00:00:00Z",
                                to_time="2026-01-03T00:00:00Z",
                                order_state="filled", instrument="EURUSD", limit=50)
    assert result["items"][0]["order"]["order_id"] == "456"
    assert captured["host"] == "https://ap-test.exness.com"
    assert captured["path"].startswith("/v1/history/accounts/123456/orders?")
    assert "from=" in captured["path"] and "to=" in captured["path"]
    assert "order_state=filled" in captured["path"]
    assert "instrument=EURUSD" in captured["path"] and "limit=50" in captured["path"]


def test_read_orders_cursor_request_only_contains_cursor_and_limit(monkeypatch):
    client = _test_client()
    client.access_point = "https://ap-test.exness.com"
    captured = {}
    def fake_get(host, path):
        captured["path"] = path
        return {"items": [], "has_more": False}
    monkeypatch.setattr(client, "_get_json", fake_get)
    client.read_orders(cursor="opaque-orders-cursor", limit=25)
    assert captured["path"] == "/v1/history/accounts/123456/orders?cursor=opaque-orders-cursor&limit=25"


@pytest.mark.parametrize("kwargs", [
    {"order_state": "pending"},
    {"order_state": []},
    {"instrument": "../EURUSD"},
    {"cursor": "opaque", "from_time": "2026-01-01T00:00:00Z"},
    {"from_time": "2026-01-01T00:00:00Z", "limit": 201},
])
def test_read_orders_rejects_invalid_filters_and_cursor_combinations(kwargs):
    client = _test_client()
    with pytest.raises(ExnessConfigError):
        client.read_orders(**kwargs)


def test_http_429_preserves_bounded_retry_after(monkeypatch):
    import exness_api

    class Response:
        status_code = 429
        is_redirect = False
        headers = {"Retry-After": "120"}

    class Client:
        def __init__(self, **kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def get(self, *args, **kwargs):
            return Response()

    monkeypatch.setattr(exness_api.httpx, "Client", Client)
    client = _test_client()
    client.access_point = "https://ap-test.exness.com"
    with pytest.raises(exness_api.ExnessAPIError, match=r"HTTP 429 retry_after_seconds=120"):
        client._get_json(client.access_point, "/v1/market-data/test")


def test_exness_candle_history_rejects_timezone_naive_start():
    client = _test_client()
    with pytest.raises(ExnessConfigError, match="timezone"):
        client.read_candles("EURUSD", "M5", "2026-01-01T00:00:00", 100, "bid")


def test_exness_api_analyze_supports_bid_ask_midpoint_candles(monkeypatch):
    import main
    from fastapi.testclient import TestClient
    from datetime import datetime, timedelta, timezone
    class FakeClient:
        @classmethod
        def from_env(cls): return cls()
        def read_candles(self, instrument, timeframe, start, count, price_type):
            start_time = datetime(2026, 1, 1, tzinfo=timezone.utc)
            candles = []
            for i in range(100):
                mid = 1.1 + i * 0.00001
                candles.append({
                    "time": (start_time + timedelta(minutes=5 * i)).isoformat().replace("+00:00", "Z"),
                    "bid": {"open": mid - 0.00005, "high": mid + 0.00005, "low": mid - 0.00015, "close": mid - 0.00005},
                    "ask": {"open": mid + 0.00005, "high": mid + 0.00015, "low": mid - 0.00005, "close": mid + 0.00005},
                    "volume": 10,
                })
            return {"candles": candles}
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeClient)
    response = TestClient(main.app).get("/exness/api/analyze", params={
        "instrument": "EURUSD", "timeframe": "5m", "start": "2026-01-01T00:00:00Z",
        "count": 100, "price_type": "both"})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["price_type"] == "mid"
    assert data["data_quality"]["completed_candles_only"] is True
    assert data["data_quality"]["spread_observations"] == 100


def test_access_point_discovery_is_cached_across_client_instances(monkeypatch):
    import exness_api
    exness_api._ACCESS_POINT_CACHE.clear()
    exness_api._RATE_LIMIT_UNTIL.clear()
    first, second = _test_client(), _test_client()
    calls = []
    monkeypatch.setattr(first, "_get_json", lambda host, path: calls.append(path) or {"account_id": first.account_id, "access_point": "https://ap-test.exness.com"})
    monkeypatch.setattr(second, "_get_json", lambda *args: (_ for _ in ()).throw(AssertionError("duplicate discovery")))
    assert first.discover_access_point() == "https://ap-test.exness.com"
    assert second.discover_access_point() == "https://ap-test.exness.com"
    assert len(calls) == 1


def test_http_429_cooldown_blocks_followup_requests_across_clients(monkeypatch):
    import exness_api
    exness_api._ACCESS_POINT_CACHE.clear()
    exness_api._RATE_LIMIT_UNTIL.clear()
    class Response:
        status_code = 429
        is_redirect = False
        headers = {"Retry-After": "45"}
    class Client:
        calls = 0
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def get(self, *args, **kwargs):
            Client.calls += 1
            return Response()
    monkeypatch.setattr(exness_api.httpx, "Client", Client)
    first, second = _test_client(), _test_client()
    with pytest.raises(exness_api.ExnessAPIError, match="HTTP 429"):
        first._get_json(first.gateway, "/v1/trading/access-point?account_id=123456")
    with pytest.raises(exness_api.ExnessAPIError, match="cooldown active"):
        second._get_json(second.gateway, "/v1/trading/access-point?account_id=123456")
    assert Client.calls == 1


def test_transient_upstream_502_is_retried_once_then_succeeds(monkeypatch):
    import exness_api
    # Isolate process-global broker cooldown state between tests.
    exness_api._ACCESS_POINT_CACHE.clear()
    exness_api._RATE_LIMIT_UNTIL.clear()

    class Response:
        is_redirect = False
        headers = {}
        def __init__(self, status_code, payload=None):
            self.status_code = status_code
            self.payload = payload or {}
        def json(self):
            return self.payload

    class Client:
        calls = 0
        def __init__(self, **kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def get(self, url, *args, **kwargs):
            Client.calls += 1
            if Client.calls == 1:
                return Response(502)
            if "/v1/trading/access-point?" in url:
                return Response(200, {"account_id": "123456", "access_point": "https://ap-test.exness.com"})
            return Response(200, {"ok": True})

    monkeypatch.setattr(exness_api.httpx, "Client", Client)
    monkeypatch.setattr(exness_api.time, "sleep", lambda seconds: None)
    client = _test_client()
    client.access_point = "https://ap-test.exness.com"
    assert client._get_json(client.access_point, "/v1/trading/test") == {"ok": True}
    # One failed Access Point request, one failed discovery payload, then the
    # bounded retry against the original host.
    assert Client.calls == 3


def test_http_429_is_not_retried(monkeypatch):
    import exness_api
    # Isolate process-global broker cooldown state between tests.
    exness_api._ACCESS_POINT_CACHE.clear()
    exness_api._RATE_LIMIT_UNTIL.clear()

    class Response:
        status_code = 429
        is_redirect = False
        headers = {"Retry-After": "30"}

    class Client:
        calls = 0
        def __init__(self, **kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def get(self, *args, **kwargs):
            Client.calls += 1
            return Response()

    monkeypatch.setattr(exness_api.httpx, "Client", Client)
    client = _test_client()
    client.access_point = "https://ap-test.exness.com"
    with pytest.raises(exness_api.ExnessAPIError, match="HTTP 429"):
        client._get_json(client.access_point, "/v1/trading/test")
    assert Client.calls == 1


@pytest.mark.parametrize(
    ("error_message", "expected_status", "expected_retry_after", "account_mode"),
    [
        ("Exness upstream HTTP 429 retry_after_seconds=45", 429, "45", "demo"),
        ("Exness HTTP 429 cooldown active retry_after_seconds=60", 429, "60", "real"),
        ("Exness upstream HTTP 502", 502, None, "demo"),
        ("Exness upstream HTTP 502", 502, None, "real"),
    ],
)
def test_exness_deals_route_maps_rate_limit_for_both_accounts_without_masking_5xx(
    monkeypatch, error_message, expected_status, expected_retry_after, account_mode
):
    import main
    from fastapi.testclient import TestClient

    class FakeClient:
        account_id = "123456"

        @classmethod
        def from_profile(cls, mode):
            assert mode == account_mode
            return cls()

        def read_account(self):
            raise ExnessAPIError(error_message)

    monkeypatch.setattr(
        main, "exness_profile_status",
        lambda: {"demo": {"configured": True}, "real": {"configured": True}},
    )
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeClient)
    response = TestClient(main.app).get(f"/exness/accounts/{account_mode}/deals")

    assert response.status_code == expected_status, response.text
    if expected_retry_after:
        assert response.headers.get("retry-after") == expected_retry_after
        assert response.json()["detail"] == "Exness rate limit active; retry after the indicated delay."
    else:
        assert "upstream HTTP 502" in response.json()["detail"]
        assert "retry-after" not in response.headers


def test_cached_access_point_is_refreshed_after_repeated_gateway_failure(monkeypatch):
    import exness_api
    exness_api._ACCESS_POINT_CACHE.clear()
    exness_api._RATE_LIMIT_UNTIL.clear()

    class Response:
        is_redirect = False
        headers = {}

        def __init__(self, status_code, payload=None):
            self.status_code = status_code
            self.payload = payload or {}

        def json(self):
            return self.payload

    class Client:
        calls = []

        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, headers=None):
            self.calls.append(url)
            if "ap-old.exness.com" in url:
                return Response(502)
            if "gateway-test.exness.com/v1/trading/access-point" in url:
                return Response(200, {"account_id": "123456", "access_point": "https://ap-new.exness.com"})
            if "ap-new.exness.com" in url:
                return Response(200, {"ok": True})
            raise AssertionError("unexpected Exness URL")

    monkeypatch.setattr(exness_api.httpx, "Client", Client)
    monkeypatch.setattr(exness_api.time, "sleep", lambda seconds: None)
    client = _test_client()
    client.access_point = "https://ap-old.exness.com"

    assert client._get_json(client.access_point, "/v1/trading/test") == {"ok": True}
    assert len(Client.calls) == 3
    assert "ap-old.exness.com" in Client.calls[0]
    assert "gateway-test.exness.com/v1/trading/access-point" in Client.calls[1]
    assert "ap-new.exness.com" in Client.calls[2]
    assert client.access_point == "https://ap-new.exness.com"


def test_auto_live_candles_accepts_nested_exness_bid_ohlc_payload():
    import time
    import main

    now = int(time.time())
    latest = (now // 60) * 60 - 60
    candles = []
    for index in range(60):
        stamp = latest - (59 - index) * 60
        price = 1.10 + index * 0.00001
        candles.append({
            "time": stamp,
            "bid": {"open": price, "high": price + 0.0001,
                    "low": price - 0.0001, "close": price + 0.00002},
            "volume": "10",
        })

    class FakeClient:
        def read_candles(self, instrument, timeframe, start, count, price_type):
            assert (instrument, timeframe, price_type) == ("AUDCAD", "M1", "bid")
            return {"candles": candles}

    result = main._auto_live_candles(FakeClient(), "AUDCAD", "1m", count=60)
    assert len(result) == 60
    assert result[-1].close == pytest.approx(1.10059 + 0.00002)
    assert result[-1].volume == 10.0


def test_auto_live_candles_still_rejects_malformed_ohlc():
    import time
    import main

    now = int(time.time())
    latest = (now // 60) * 60 - 60
    candles = []
    for index in range(60):
        stamp = latest - (59 - index) * 60
        price = 1.10 + index * 0.00001
        candles.append({"time": stamp, "open": price, "high": price + 0.0001,
                       "low": price - 0.0001, "close": price, "volume": 10})
    candles[-1]["bid"] = {"open": 1.1, "high": 1.0, "low": 1.2, "close": 1.1}

    class FakeClient:
        def read_candles(self, *args, **kwargs):
            return {"candles": candles}

    with pytest.raises(ValueError, match="Invalid OHLC"):
        main._auto_live_candles(FakeClient(), "AUDCAD", "1m", count=60)



def test_exness_deals_502_keeps_one_detailed_event_without_generic_duplicate(tmp_path, monkeypatch):
    import main
    import ai_supervisor
    from fastapi.testclient import TestClient

    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "diagnostics.sqlite3"))

    class FakeClient:
        account_id = "123456"

        @classmethod
        def from_profile(cls, mode):
            return cls()

        def read_account(self):
            raise ExnessAPIError("Exness upstream HTTP 502")

    monkeypatch.setattr(
        main, "exness_profile_status",
        lambda: {"demo": {"configured": True}, "real": {"configured": True}},
    )
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeClient)

    response = TestClient(main.app).get(
        "/exness/accounts/demo/deals", headers={"x-tsl-request-id": "edge-test-502"}
    )
    assert response.status_code == 502

    events = ai_supervisor.recent_events("demo", 20)
    errors = [event for event in events if event.get("event_type") == "exception"
              and event.get("payload", {}).get("request_path") == "/exness/accounts/demo/deals"]
    assert len(errors) == 1
    payload = errors[0]["payload"]
    assert payload["error_type"] == "exness_upstream_error"
    assert payload["stack_signature"]
    assert payload["edge_request_id"] == "edge-test-502"
    assert "account_verification" in payload["diagnostic_summary"]


def test_account_read_refreshes_access_point_after_upstream_502(monkeypatch):
    import exness_api

    client = _test_client()
    client.access_point = "https://ap-old.exness.com"
    calls = []

    class FakeResponse:
        def __init__(self, status_code, payload, headers=None):
            self.status_code = status_code
            self._payload = payload
            self.headers = headers or {}
            self.is_redirect = False

        def json(self):
            return self._payload

    class FakeHttpClient:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, headers):
            calls.append(url)
            assert headers["User-Agent"] == f"TradeSignalLab/{API_VERSION}"
            assert headers["Accept"] == "application/json"
            if url.startswith("https://ap-old.exness.com/"):
                return FakeResponse(502, {}, {"Retry-After": "0"})
            if url.startswith("https://gateway-test.exness.com/v1/trading/access-point"):
                return FakeResponse(200, {"account_id": "123456", "access_point": "https://ap-new.exness.com"})
            if url.startswith("https://ap-new.exness.com/"):
                return FakeResponse(200, {"account_id": "123456", "settings": {}})
            raise AssertionError("Unexpected Exness request host/path")

    monkeypatch.setattr(exness_api.httpx, "Client", FakeHttpClient)
    monkeypatch.setattr(exness_api.time, "sleep", lambda _: None)

    result = client.read_account()

    assert result["account_id"] == "123456"
    assert client.access_point == "https://ap-new.exness.com"
    assert len([url for url in calls if url.startswith("https://ap-old.exness.com/")]) == 1
    assert len([url for url in calls if url.startswith("https://gateway-test.exness.com/")]) == 1
    assert len([url for url in calls if url.startswith("https://ap-new.exness.com/")]) == 1


def test_account_read_does_not_retry_stale_access_point_if_refresh_fails(monkeypatch):
    import exness_api

    client = _test_client()
    client.access_point = "https://ap-stale.exness.com"
    calls = []

    class FakeResponse:
        def __init__(self, status_code, payload=None, headers=None):
            self.status_code = status_code
            self._payload = payload or {}
            self.headers = headers or {}
            self.is_redirect = False

        def json(self):
            return self._payload

    class FakeHttpClient:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, headers):
            calls.append(url)
            if url.startswith("https://ap-stale.exness.com/"):
                return FakeResponse(502, {}, {"Retry-After": "0"})
            if url.startswith("https://gateway-test.exness.com/"):
                return FakeResponse(503, {}, {"Retry-After": "0"})
            raise AssertionError("Stale Access Point must not be retried")

    monkeypatch.setattr(exness_api.httpx, "Client", FakeHttpClient)
    monkeypatch.setattr(exness_api.time, "sleep", lambda _: None)

    with pytest.raises(ExnessAPIError, match="HTTP 502.*access_point_refresh=failed"):
        client.read_account()

    assert len([url for url in calls if url.startswith("https://ap-stale.exness.com/")]) == 1
    assert len([url for url in calls if url.startswith("https://gateway-test.exness.com/")]) == 2


def test_retry_after_supports_http_date_and_bounds_wait():
    from datetime import datetime, timedelta, timezone
    from email.utils import format_datetime
    from exness_api import _retry_delay_seconds

    retry_at = datetime.now(timezone.utc) + timedelta(seconds=30)
    delay = _retry_delay_seconds({"Retry-After": format_datetime(retry_at, usegmt=True)})
    assert 0.25 <= delay <= 5.0
    assert _retry_delay_seconds({"Retry-After": "99999"}, maximum=900.0) <= 900.0



def test_official_dns_widget_gateway_hosts_are_accepted():
    from exness_api import _discovery_gateway_url

    assert _discovery_gateway_url("https://api.exness.com") == "https://api.exness.com"
    assert _discovery_gateway_url("https://api.exness-api.com") == "https://api.exness-api.com"
    assert _discovery_gateway_url("https://gateway-test.exness.com") == "https://gateway-test.exness.com"


def test_access_point_discovery_rejects_account_id_mismatch(monkeypatch):
    import exness_api

    client = _test_client()
    class FakeResponse:
        status_code = 200
        headers = {}
        is_redirect = False
        def json(self):
            return {"account_id": "999999", "access_point": "https://ap-other.exness.com"}

    class FakeHttpClient:
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def get(self, url, headers): return FakeResponse()

    monkeypatch.setattr(exness_api.httpx, "Client", FakeHttpClient)
    with pytest.raises(ExnessAPIError, match="account_id did not match"):
        client.discover_access_point(force=True)

def test_read_candles_respects_effective_exness_account_limit(monkeypatch):
    client = _test_client()
    client.access_point = "https://ap-test.exness.com"
    from exness_api import _CANDLE_LIMIT_CACHE
    _CANDLE_LIMIT_CACHE.pop(client._state_key, None)
    calls = {"candles": 0, "limits": 0}

    def fake_get(host, path):
        calls["candles"] += 1
        return {"candles": []}

    def fake_limits():
        calls["limits"] += 1
        return {"limits": {"rest": {"methods": [
            {"http_method": "GET", "path": "/v1/market-data/accounts/:account_id/candles",
             "limits": {"max_candles_per_request": 512}}
        ]}}}

    monkeypatch.setattr(client, "_get_json", fake_get)
    monkeypatch.setattr(client, "read_limits", fake_limits)
    client.read_candles("EURUSD", "H1", "2026-01-01T00:00:00Z", 512, "bid")
    with pytest.raises(ExnessConfigError, match=r"account limit \(512\)"):
        client.read_candles("EURUSD", "H1", "2026-01-01T00:00:00Z", 513, "bid")
    assert calls == {"candles": 1, "limits": 1}

