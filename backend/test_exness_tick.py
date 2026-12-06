import json
from datetime import datetime, timezone, timedelta
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization
import pytest

from exness_api import ExnessReadOnlyClient, ExnessAPIError


def _client():
    key = Ed25519PrivateKey.generate()
    seed = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    client = ExnessReadOnlyClient("exnsk-test", (seed + public).hex(), "123456", "https://gateway-test.exness.com")
    client.access_point = "https://ap-123.exness.com"
    return client


def test_read_tick_uses_signed_dedicated_stream_and_returns_fresh_bid_ask(monkeypatch):
    import websockets.sync.client
    captured = {}
    class FakeSocket:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def send(self, message): captured["subscription"] = json.loads(message)
        def recv(self, timeout):
            return json.dumps({"instrument": "EURUSD", "bid": 1.1, "ask": 1.1002,
                "timestamp": datetime.now(timezone.utc).isoformat()})
    def fake_connect(url, **kwargs):
        captured["url"] = url
        captured["headers"] = kwargs["additional_headers"]
        return FakeSocket()
    monkeypatch.setattr(websockets.sync.client, "connect", fake_connect)
    tick = _client().read_tick("EURUSD")
    assert tick["instrument"] == "EURUSD"
    assert tick["bid"] == 1.1 and tick["ask"] == 1.1002
    assert captured["subscription"]["subscribe"] == {"event": "ticks", "instruments": ["EURUSD"]}
    assert captured["url"].endswith("/v1/server-events/accounts/123456/ws/ticks")
    assert captured["headers"]["EXN-IDEMPOTENCY-KEY"] == ""


def test_read_tick_rejects_stale_market_quote(monkeypatch):
    import websockets.sync.client
    class FakeSocket:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def send(self, message): pass
        def recv(self, timeout):
            stale = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
            return json.dumps({"instrument": "EURUSD", "bid": 1.1, "ask": 1.1002,
                "timestamp": stale})
    monkeypatch.setattr(websockets.sync.client, "connect", lambda *a, **k: FakeSocket())
    with pytest.raises(ExnessAPIError, match="stale"):
        _client().read_tick("EURUSD")
