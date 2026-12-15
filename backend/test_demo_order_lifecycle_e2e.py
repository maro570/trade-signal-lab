"""Offline E2E coverage for the Exness Demo order transport and durable journal."""
from __future__ import annotations

import importlib

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import exness_api
import exness_live
import live_execution_store

ACCOUNT_ID = "123456"
GATEWAY = "https://api.exness.com"
ACCESS_POINT = "https://api.exness.com"
OPEN_KEY = "demo-open-idem-001"
CLOSE_KEY = "demo-close-idem-001"


def _private_key_text():
    key = Ed25519PrivateKey.generate()
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii")


def _install_mock_transport(monkeypatch, handler):
    real_client = httpx.Client

    def client_factory(*, timeout=None, follow_redirects=False, **kwargs):
        assert follow_redirects is False
        return real_client(
            transport=httpx.MockTransport(handler),
            timeout=timeout,
            follow_redirects=False,
        )

    monkeypatch.setattr(exness_api.httpx, "Client", client_factory)
    monkeypatch.setattr(exness_live.httpx, "Client", client_factory)


def _client():
    return exness_live.ExnessLiveClient(
        api_key="offline-test-api-key",
        private_key_text=_private_key_text(),
        account_id=ACCOUNT_ID,
        discovery_base_url=GATEWAY,
        timeout=0.2,
    )


def _conditions():
    return {
        "trade_mode": "enabled", "volume_min": "0.01",
        "volume_max": "100", "volume_step": "0.01", "point_digits": 5,
    }


def test_demo_order_lifecycle_reconciles_journal_and_survives_restart(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "journal.sqlite3"))
    calls = {"post": 0, "delete": 0}
    seen_keys = []

    def broker(request):
        path = request.url.path
        if path == "/v1/trading/access-point":
            return httpx.Response(200, json={
                "account_id": ACCOUNT_ID, "access_point": ACCESS_POINT
            })
        if path.endswith("/instruments/EURUSD/conditions"):
            return httpx.Response(200, json=_conditions())
        if path.endswith("/positions") and request.method == "POST":
            calls["post"] += 1
            key = request.headers.get("EXN-IDEMPOTENCY-KEY", "")
            seen_keys.append(key)
            return httpx.Response(202, json={
                "operation_id": "70001", "status": "accepted",
                "client_request_id": key,
            })
        if path.endswith("/operations/70001"):
            return httpx.Response(200, json={"operation_id": "70001", "status": "completed"})
        if path.endswith("/positions") and request.method == "GET":
            return httpx.Response(200, json={"items": [{
                "position_id": "90001", "instrument": "EURUSD",
                "side": "buy", "volume": "0.01", "status": "open",
            }]})
        if path.endswith("/positions/90001") and request.method == "DELETE":
            calls["delete"] += 1
            key = request.headers.get("EXN-IDEMPOTENCY-KEY", "")
            seen_keys.append(key)
            return httpx.Response(202, json={
                "operation_id": "70002", "status": "accepted",
                "client_request_id": key,
            })
        if path.endswith("/operations/70002"):
            return httpx.Response(200, json={"operation_id": "70002", "status": "completed"})
        return httpx.Response(404, json={"error": "unexpected_mock_route"})

    _install_mock_transport(monkeypatch, broker)
    payload = {"instrument": "EURUSD", "side": "buy", "volume": "0.01"}
    live_execution_store.reserve_request(OPEN_KEY, payload, 3)
    client = _client()

    opened = client.open_position("EURUSD", "buy", "0.01", OPEN_KEY, "1.09000", "1.11000")
    assert opened["client_request_id"] == OPEN_KEY
    live_execution_store.update_request(OPEN_KEY, "accepted", "70001", "Demo open accepted")
    assert client.read_operation_status("70001")["status"] == "completed"
    positions = client._get_json(ACCESS_POINT, f"/v1/trading/accounts/{ACCOUNT_ID}/positions")
    assert positions["items"][0]["position_id"] == "90001"

    live_execution_store.reserve_request(CLOSE_KEY, {
        "action": "close", "instrument": "EURUSD", "side": "buy",
        "volume": "0.01", "position_id": "90001",
    }, 3)
    closed = client.close_position("90001", CLOSE_KEY, "0.01")
    assert closed["client_request_id"] == CLOSE_KEY
    live_execution_store.update_request(CLOSE_KEY, "accepted", "70002", "Demo close accepted")
    assert client.read_operation_status("70002")["status"] == "completed"
    live_execution_store.update_request(CLOSE_KEY, "closed", "70002", "Demo close reconciled")

    rows = {row["idempotency_key"]: row for row in live_execution_store.recent_requests(10)}
    assert rows[OPEN_KEY]["status"] == "accepted"
    assert rows[OPEN_KEY]["operation_id"] == "70001"
    assert rows[CLOSE_KEY]["status"] == "closed"
    assert rows[CLOSE_KEY]["operation_id"] == "70002"
    assert calls == {"post": 1, "delete": 1}
    assert seen_keys.count(OPEN_KEY) == 1
    assert seen_keys.count(CLOSE_KEY) == 1

    importlib.reload(live_execution_store)
    with pytest.raises(ValueError, match="already been used"):
        live_execution_store.reserve_request(OPEN_KEY, payload, 3)
    assert calls["post"] == 1, "restart must never resend an already-reserved request"


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        ("timeout", "outcome_not_confirmed_reconcile_before_retry"),
        ("server_error", "outcome_not_confirmed_reconcile_before_retry"),
        ("redirect", "redirect"),
        ("malformed_202", "invalid mutation acknowledgement"),
    ],
)
def test_demo_open_failures_never_retry_mutating_post(
    monkeypatch, tmp_path, failure, expected
):
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / f"{failure}.sqlite3"))
    calls = {"post": 0}

    def broker(request):
        if request.url.path == "/v1/trading/access-point":
            return httpx.Response(200, json={
                "account_id": ACCOUNT_ID, "access_point": ACCESS_POINT
            })
        if request.url.path.endswith("/instruments/EURUSD/conditions"):
            return httpx.Response(200, json=_conditions())
        if request.method == "POST" and request.url.path.endswith("/positions"):
            calls["post"] += 1
            if failure == "timeout":
                raise httpx.ReadTimeout("simulated broker timeout", request=request)
            if failure == "server_error":
                return httpx.Response(500, json={"code": 5000, "error_message": "UPSTREAM_ERROR"})
            if failure == "redirect":
                return httpx.Response(307, headers={"Location": ACCESS_POINT + request.url.path})
            if failure == "malformed_202":
                return httpx.Response(202, json={"status": "accepted"})
        return httpx.Response(404)

    _install_mock_transport(monkeypatch, broker)
    client = _client()
    with pytest.raises(exness_api.ExnessAPIError, match=expected):
        client.open_position(
            "EURUSD", "buy", "0.01", f"demo-{failure}-idem-001",
            "1.09000", "1.11000",
        )
    assert calls["post"] == 1, "mutating POST must not be retried after an uncertain result"
