import base64, json
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from exness_live import signed_mutation_headers


def _decode(s):
    return base64.urlsafe_b64decode(s + '=' * (-len(s) % 4))


def test_signed_post_headers_bind_exact_body_and_idempotency():
    key = Ed25519PrivateKey.generate()
    body = b'{"instrument":"EURUSD","side":"buy","volume":"0.01"}'
    headers = signed_mutation_headers('exnsk-test', key, 'POST', '/v1/trading/accounts/123/positions', body, 'test-order-001', 1770000000000)
    payload = _decode(headers['EXN-DATA'])
    key.public_key().verify(_decode(headers['EXN-SIGN']), payload)
    data = json.loads(payload)
    import hashlib
    from exness_live import _b64url
    assert data['method'] == 'POST'
    assert data['path'] == '/v1/trading/accounts/123/positions'
    assert data['idempotency_key'] == headers['EXN-IDEMPOTENCY-KEY'] == 'test-order-001'
    assert data['body_hash'] == _b64url(hashlib.sha256(body).digest())


def test_mutation_rejects_bad_idempotency_key():
    with pytest.raises(ValueError):
        signed_mutation_headers('k', Ed25519PrivateKey.generate(), 'POST', '/x', b'{}', 'bad key', 1)


def test_live_route_is_disabled_by_default(monkeypatch):
    import main
    from fastapi.testclient import TestClient
    monkeypatch.delenv('LIVE_TRADING_ENABLED', raising=False)
    response = TestClient(main.app).post('/exness/live/open-position?account_mode=real', json={
        'instrument':'EURUSD','side':'buy','volume':'0.01',
        'stop_loss_price':'1.0000','take_profit_price':'1.0100',
        'idempotency_key':'manual-test-001'})
    assert response.status_code == 423
    assert 'disabled' in response.json()['detail'].lower()


def test_live_status_reports_disabled(monkeypatch):
    import main
    from fastapi.testclient import TestClient
    monkeypatch.setenv('LIVE_TRADING_ENABLED', 'false')
    monkeypatch.setenv('LIVE_TRADING_MAX_DAILY_TRADES', '9')
    monkeypatch.setenv('LIVE_AUTO_MAX_DAILY_LOSS_PCT', '5')
    data = TestClient(main.app).get('/exness/live/status').json()
    assert data['live_trading_enabled'] is False
    assert data['automatic_execution'] is False
    assert data['automatic_execution_blocker']
    assert data['execution'] == 'disabled'
    assert data['live_controls']['max_daily_requests_default'] == 3
    assert data['limits']['max_daily_loss_pct'] == 2


def test_instrument_volume_and_price_rules_are_checked():
    from decimal import Decimal
    from exness_live import validate_instrument_volume, validate_price_precision
    conditions = {"volume_min": "0.01", "volume_max": "2.00", "volume_step": "0.01", "point_digits": 5}
    validate_instrument_volume("0.01", conditions)
    validate_price_precision("SL", "1.23456", conditions)
    with pytest.raises(ValueError, match="volume_step"):
        validate_instrument_volume("0.015", conditions, hard_cap=Decimal("1"))
    with pytest.raises(ValueError, match="0.01 hard safety cap"):
        validate_instrument_volume("0.02", conditions, hard_cap=Decimal("0.01"))
    with pytest.raises(ValueError, match="precision"):
        validate_price_precision("SL", "1.234567", conditions)


def test_live_close_is_signed_delete_with_exact_path_and_query(monkeypatch):
    from exness_live import ExnessLiveClient
    from exness_api import _load_private_key
    key = Ed25519PrivateKey.generate()
    from cryptography.hazmat.primitives import serialization
    seed = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    client = ExnessLiveClient("synthetic-key", (seed + pub).hex(), "123456", "https://gateway-test.exness.com")
    client.access_point = "https://ap-test.exness.com"
    captured = {}
    monkeypatch.setattr(client, "_mutate_json", lambda method, path, body, idem: captured.update(method=method, path=path, body=body, idem=idem) or {"operation_id": "12345", "status": "accepted"})
    result = client.close_position("98765", "close-test-001", "0.01")
    assert result["status"] == "accepted"
    assert captured == {"method": "DELETE", "path": "/v1/trading/accounts/123456/positions/98765?volume=0.01", "body": b"", "idem": "close-test-001"}


def test_live_close_route_is_disabled_by_default(monkeypatch):
    import main
    from fastapi.testclient import TestClient
    monkeypatch.delenv("LIVE_TRADING_ENABLED", raising=False)
    response = TestClient(main.app).delete("/exness/live/positions/12345?account_mode=real", headers={"X-Idempotency-Key": "close-test-001"})
    assert response.status_code == 423


def test_live_preflight_is_read_only_and_returns_instrument_rules(monkeypatch):
    import main
    from fastapi.testclient import TestClient
    class FakeReadClient:
        @classmethod
        def from_env(cls): return cls()
        def read_account(self): return {"settings": {"currency": "USD", "trade_mode": "enabled", "account_status": "active"}}
        def read_instrument_conditions(self, instrument):
            return {"instrument": instrument, "trade_mode": "enabled", "volume_min": "0.01",
                    "volume_max": "200", "volume_step": "0.01", "point_digits": 5}
        def read_snapshot(self): return {"positions": [], "account_state": {"balance": "500.00", "equity": "500.00"}}
        def read_deals(self, **kwargs): return {"items": [], "has_more": False}
        def read_limits(self): return {"rest": {"limit": 10}}
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    response = TestClient(main.app).get("/exness/live/preflight", params={"instrument": "EURUSD"})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["execution"] == "read_only_preflight_no_orders_sent"
    assert data["instrument_conditions"]["volume_step"] == "0.01"
    assert data["open_positions_count"] == 0


@pytest.mark.parametrize("account_mode", ["demo", "real"])
def test_live_operation_status_reconciles_selected_profile_journal(monkeypatch, tmp_path, account_mode):
    import main
    from fastapi.testclient import TestClient
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "live.sqlite3"))
    from live_execution_store import reserve_request
    reserve_request(f"{account_mode}:operation-test-001", {"instrument": "EURUSD", "side": "buy", "volume": "0.01"}, 3)
    class FakeReadClient:
        @classmethod
        def from_profile(cls, mode):
            assert mode == account_mode
            return cls()
        def read_operation_status(self, operation_id):
            return {"operation_id": operation_id, "client_request_id": "operation-test-001", "status": "confirmed"}
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    response = TestClient(main.app).get(
        "/exness/live/operations/12345", params={"account_mode": account_mode}
    )
    assert response.status_code == 200
    assert response.json()["final_execution_confirmed"] is True
    from live_execution_store import recent_requests
    assert recent_requests()[0]["status"] == "confirmed"


def test_open_route_blocks_account_close_only_before_reserving_or_sending(monkeypatch, tmp_path):
    import main
    from fastapi.testclient import TestClient
    # Test fixture explicitly simulates a verified durable host volume.
    monkeypatch.setenv("TSL_JOURNAL_PERSISTENT", "true")
    monkeypatch.setenv("LIVE_TRADING_ENABLED", "true")
    monkeypatch.setenv("LIVE_TRADING_REAL_ENABLED", "true")
    monkeypatch.setenv("APP_CONFIG_TOKEN", "z" * 40)
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "live.sqlite3"))
    class FakeLiveClient:
        @classmethod
        def from_profile(cls, mode):
            assert mode == "real"
            return cls()
        def read_account(self): return {"settings": {"trade_mode": "enabled", "account_status": "close_only"}}
        def open_position(self, *args, **kwargs): raise AssertionError("must not send")
    monkeypatch.setattr(main, "ExnessLiveClient", FakeLiveClient)
    response = TestClient(main.app).post("/exness/live/open-position?account_mode=real", headers={"X-Live-Trade-Confirm": "z" * 40}, json={
        "instrument": "EURUSD", "side": "buy", "volume": "0.01", "stop_loss_price": "1.00000",
        "take_profit_price": "1.01000", "idempotency_key": "blocked-test-001"})
    assert response.status_code == 422
    assert "account is not active" in response.json()["detail"]


def test_preflight_flags_stock_and_index_instruments_as_unsupported(monkeypatch):
    import main
    from fastapi.testclient import TestClient
    class FakeReadClient:
        @classmethod
        def from_env(cls): return cls()
        def read_account(self): return {"settings": {"currency": "USD", "trade_mode": "enabled", "account_status": "active"}}
        def read_instrument_conditions(self, instrument):
            return {"instrument": instrument, "category": "Indices", "trade_mode": "enabled"}
        def read_snapshot(self): return {"positions": [], "account_state": {}}
        def read_limits(self): return {"limits": {}}
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    response = TestClient(main.app).get("/exness/live/preflight", params={"instrument": "US30"})
    assert response.status_code == 200
    assert "instrument_category_not_supported_by_trader_api" in response.json()["readiness_blockers"]


def test_demo_profile_order_path_is_disabled_by_default(monkeypatch):
    import main
    from fastapi.testclient import TestClient
    monkeypatch.setenv("LIVE_TRADING_DEMO_ENABLED", "false")
    monkeypatch.setenv("LIVE_TRADING_REAL_ENABLED", "false")
    response = TestClient(main.app).post("/exness/live/open-position?account_mode=demo", json={
        "instrument": "EURUSD", "side": "buy", "volume": "0.01",
        "stop_loss_price": "1.00000", "take_profit_price": "1.01000",
        "idempotency_key": "demo-profile-order-001"})
    assert response.status_code == 423
    assert "disabled" in response.json()["detail"].lower()

def test_demo_position_close_is_disabled_by_default(monkeypatch):
    import main
    from fastapi.testclient import TestClient
    monkeypatch.setenv("LIVE_TRADING_DEMO_ENABLED", "false")
    monkeypatch.setenv("LIVE_TRADING_REAL_ENABLED", "true")
    response = TestClient(main.app).delete(
        "/exness/live/positions/12345?account_mode=demo",
        headers={"X-Idempotency-Key": "demo-close-denied-001"})
    assert response.status_code == 423
    assert "disabled" in response.json()["detail"].lower()

def test_real_order_ack_reconciliation_and_close_lifecycle(monkeypatch, tmp_path):
    """Exercise the full API lifecycle with a fake broker; never contacts Exness."""
    import main
    from fastapi.testclient import TestClient
    # Test fixture explicitly simulates a verified durable host volume.
    monkeypatch.setenv("TSL_JOURNAL_PERSISTENT", "true")

    monkeypatch.setenv("LIVE_TRADING_REAL_ENABLED", "true")
    monkeypatch.setenv("APP_CONFIG_TOKEN", "r" * 40)
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "lifecycle.sqlite3"))

    state = {"positions": [], "operations": {}}

    class FakeExnessClient:
        @classmethod
        def from_profile(cls, mode):
            assert mode == "real"
            return cls()

        def read_account(self):
            return {"settings": {"currency": "USD", "trade_mode": "enabled", "account_status": "active"}}

        def read_instrument_conditions(self, instrument):
            return {"instrument": instrument, "trade_mode": "enabled", "category": "forex",
                    "volume_min": "0.01", "volume_max": "2.00", "volume_step": "0.01",
                    "point_digits": 5}

        def read_snapshot(self):
            return {"positions": list(state["positions"]), "account_state": {"balance": "500.00", "equity": "500.00"}}
        def read_deals(self, **kwargs): return {"items": [], "has_more": False}

        def read_tick(self, instrument):
            return {"instrument": instrument, "bid": 1.1, "ask": 1.1002,
                    "timestamp": "2026-11-29T15:00:00+00:00"}

        def open_position(self, instrument, side, volume, idem, stop_loss, take_profit, hard_cap=None):
            state["operations"]["101"] = {"client_request_id": idem, "status": "confirmed"}
            state["positions"] = [{"position_id": "9001", "instrument": instrument, "side": side,
                                   "volume": volume, "stop_loss_price": stop_loss,
                                   "take_profit_price": take_profit}]
            return {"operation_id": "101", "status": "accepted", "client_request_id": idem}

        def read_operation_status(self, operation_id):
            return {"operation_id": operation_id, **state["operations"][operation_id]}

        def close_position(self, position_id, idem):
            assert position_id == "9001"
            state["operations"]["102"] = {"client_request_id": idem, "status": "confirmed"}
            state["positions"] = []
            return {"operation_id": "102", "status": "accepted", "client_request_id": idem}

    monkeypatch.setattr(main, "ExnessLiveClient", FakeExnessClient)
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeExnessClient)
    client = TestClient(main.app)

    opened = client.post("/exness/live/open-position?account_mode=real",
        headers={"X-Live-Trade-Confirm": "r" * 40},
        json={"instrument": "EURUSD", "side": "buy", "volume": "0.01",
              "stop_loss_price": "1.09000", "take_profit_price": "1.12000",
              "idempotency_key": "real-lifecycle-open-001"})
    assert opened.status_code == 200, opened.text
    assert opened.json()["request_accepted"] is True
    assert opened.json()["final_execution_confirmed"] is False

    opened_status = client.get("/exness/live/operations/101?account_mode=real")
    assert opened_status.status_code == 200, opened_status.text
    assert opened_status.json()["final_execution_confirmed"] is True

    closed = client.delete("/exness/live/positions/9001?account_mode=real",
        headers={"X-Live-Trade-Confirm": "r" * 40,
                 "X-Idempotency-Key": "real-lifecycle-close-001"})
    assert closed.status_code == 200, closed.text
    assert closed.json()["close_request_accepted"] is True
    assert closed.json()["final_close_confirmed"] is False

    closed_status = client.get("/exness/live/operations/102?account_mode=real")
    assert closed_status.status_code == 200, closed_status.text
    assert closed_status.json()["final_execution_confirmed"] is True
    from live_execution_store import recent_requests
    close_row = next(x for x in recent_requests() if x["idempotency_key"] == "real:real-lifecycle-close-001")
    assert close_row["action"] == "close"
    assert close_row["status"] == "confirmed"
    assert close_row["operation_id"] == "102"
    assert state["positions"] == []


def test_demo_profile_enforces_three_daily_open_requests(monkeypatch, tmp_path):
    import main
    from fastapi.testclient import TestClient
    # Test fixture explicitly simulates a verified durable host volume.
    monkeypatch.setenv("TSL_JOURNAL_PERSISTENT", "true")
    monkeypatch.setenv("LIVE_TRADING_DEMO_ENABLED", "true")
    monkeypatch.setenv("LIVE_TRADING_MAX_DAILY_TRADES", "3")
    monkeypatch.setenv("APP_CONFIG_TOKEN", "d" * 40)
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "demo-live.sqlite3"))
    captured = {}
    class FakeLiveClient:
        @classmethod
        def from_profile(cls, mode):
            captured["mode"] = mode
            return cls()
        def read_account(self):
            return {"settings": {"currency": "USD", "trade_mode": "enabled", "account_status": "active"}}
        def read_instrument_conditions(self, instrument):
            return {"trade_mode": "enabled", "category": "forex", "point_digits": 5}
        def read_tick(self, instrument):
            return {"instrument": instrument, "bid": 1.1, "ask": 1.1002,
                    "timestamp": "2026-11-29T15:00:00+00:00"}
        def read_snapshot(self):
            return {"positions": [], "account_state": {"balance": "500.00", "equity": "500.00"}}
        def read_deals(self, **kwargs):
            return {"items": [], "has_more": False}
        def open_position(self, instrument, side, volume, idem, sl, tp, hard_cap=None):
            captured["order"] = (instrument, side, volume, idem, sl, tp)
            return {"operation_id": "12345", "status": "accepted"}
    monkeypatch.setattr(main, "ExnessLiveClient", FakeLiveClient)
    client = TestClient(main.app)
    for index in range(1, 4):
        response = client.post(
            "/exness/live/open-position?account_mode=demo",
            headers={"X-Live-Trade-Confirm": "d" * 40},
            json={"instrument": "EURUSD", "side": "buy", "volume": "0.01",
                  "stop_loss_price": "1.00000", "take_profit_price": "1.01000",
                  "idempotency_key": f"demo-order-{index:03d}"})
        assert response.status_code == 200, response.text
        assert response.json()["account_mode"] == "demo"

    blocked = client.post(
        "/exness/live/open-position?account_mode=demo",
        headers={"X-Live-Trade-Confirm": "d" * 40},
        json={"instrument": "EURUSD", "side": "buy", "volume": "0.01",
              "stop_loss_price": "1.00000", "take_profit_price": "1.01000",
              "idempotency_key": "demo-order-004"})
    assert blocked.status_code == 422
    assert blocked.json()["detail"] == "Daily live request limit reached"
    assert captured["mode"] == "demo"
    assert captured["order"][0:3] == ("EURUSD", "buy", "0.01")


def test_demo_profile_can_close_confirmed_position_when_demo_gate_is_enabled(monkeypatch, tmp_path):
    import main
    from fastapi.testclient import TestClient
    monkeypatch.setenv("LIVE_TRADING_DEMO_ENABLED", "true")
    monkeypatch.setenv("APP_CONFIG_TOKEN", "d" * 40)
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "demo-close.sqlite3"))
    captured = {}
    class FakeLiveClient:
        @classmethod
        def from_profile(cls, mode):
            captured["mode"] = mode
            return cls()
        def read_account(self):
            return {"settings": {"currency": "USD", "trade_mode": "enabled", "account_status": "active"}}
        def read_snapshot(self):
            return {"positions": [{"position_id": "777", "instrument": "EURUSD",
                                   "direction": "buy", "volume": "0.01"}]}
        def close_position(self, position_id, idem):
            captured["close"] = (position_id, idem)
            return {"operation_id": "12346", "status": "accepted"}
    monkeypatch.setattr(main, "ExnessLiveClient", FakeLiveClient)
    response = TestClient(main.app).delete(
        "/exness/live/positions/777?account_mode=demo",
        headers={"X-Idempotency-Key": "demo-close-001",
                 "X-Live-Trade-Confirm": "d" * 40})
    assert response.status_code == 200, response.text
    assert response.json()["account_mode"] == "demo"
    assert captured == {"mode": "demo", "close": ("777", "demo-close-001")}

def test_mutation_upstream_5xx_exposes_only_safe_diagnostics_without_retry(monkeypatch):
    from exness_live import ExnessLiveClient
    from exness_api import ExnessAPIError
    from cryptography.hazmat.primitives import serialization

    key = Ed25519PrivateKey.generate()
    seed = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                             serialization.NoEncryption())
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    client = ExnessLiveClient("synthetic-key", (seed + pub).hex(), "123456",
                              "https://gateway-test.exness.com")
    client.access_point = "https://ap-test.exness.com"
    calls = {"count": 0}

    class FakeResponse:
        status_code = 503
        headers = {
            "content-type": "application/json",
            "x-request-id": "exn-request-503",
        }
        is_redirect = False

        @staticmethod
        def json():
            return {
                "code": 2,
                "error_message": "SYSTEM_TEMPORARY_UNAVAILABLE",
                "private_detail": "must-never-be-reflected",
            }

    class FakeHTTPClient:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def request(self, *args, **kwargs):
            calls["count"] += 1
            return FakeResponse()

    monkeypatch.setattr("exness_live.httpx.Client", lambda **kwargs: FakeHTTPClient())
    with pytest.raises(ExnessAPIError) as error:
        client._mutate_json(
            "POST", "/v1/trading/accounts/123456/positions", b'{"instrument":"EURUSD"}',
            "diagnostic-order-001",
        )

    message = str(error.value)
    assert "HTTP 503" in message
    assert "ap-test.exness.com" in message
    assert "/accounts/<account>/positions" in message
    assert "broker_code=2" in message
    assert "broker_error=SYSTEM_TEMPORARY_UNAVAILABLE" in message
    assert "request_id=exn-request-503" in message
    assert "must-never-be-reflected" not in message
    assert calls["count"] == 1
    assert "outcome_not_confirmed_reconcile_before_retry" in message



@pytest.mark.parametrize("account_mode", ["demo", "real"])
def test_live_journal_requires_and_filters_selected_account_profile(monkeypatch, tmp_path, account_mode):
    import main
    from fastapi.testclient import TestClient
    from live_execution_store import reserve_request

    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "journal-scope.sqlite3"))
    for mode in ("demo", "real"):
        reserve_request(
            f"{mode}:journal-scope-{mode}",
            {"instrument": "EURUSD", "side": "buy", "volume": "0.01"},
            3,
        )

    client = TestClient(main.app)
    missing = client.get("/exness/live/journal")
    assert missing.status_code == 422
    response = client.get("/exness/live/journal", params={"account_mode": account_mode})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["account_mode"] == account_mode
    assert payload["requests"]
    assert all(row["idempotency_key"].startswith(f"{account_mode}:") for row in payload["requests"])

def test_a_demo_sized_lot_passes_only_with_the_demo_cap():
    """The submission path used to carry its own 0.01 default, so a clamped demo lot was
    refused at the last step after the order had already been built and shown for approval."""
    from decimal import Decimal
    from exness_live import validate_instrument_volume

    conditions = {"volume_min": "0.01", "volume_max": "200", "volume_step": "0.01", "point_digits": 2}
    validate_instrument_volume("0.04", conditions, hard_cap=Decimal("0.10"))
    validate_instrument_volume("0.09", conditions, hard_cap=Decimal("0.10"))
    with pytest.raises(ValueError, match="hard safety cap"):
        validate_instrument_volume("0.04", conditions)
    with pytest.raises(ValueError, match="hard safety cap"):
        validate_instrument_volume("0.04", conditions, hard_cap=Decimal("0.01"))


def test_open_position_forwards_the_cap_it_is_given():
    import inspect
    from exness_live import ExnessLiveClient

    signature = inspect.signature(ExnessLiveClient.open_position)
    assert signature.parameters["hard_cap"].default is None
