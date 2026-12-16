import json
import sqlite3
import urllib.request

import pytest

from research.fetch_forecast_snapshot import fetch_forecast_snapshot, _validate_snapshot


def snapshot_payload(rows=None):
    rows = rows if rows is not None else [{
        "symbol": "EURUSD",
        "timeframe": "5m",
        "model": "chronos_2",
        "horizon_candles": 1,
        "origin_close": 1.08,
        "forecast_close": 1.081,
        "actual_close": 1.082,
        "created_at": 100,
        "resolved_at": 200,
        "account_mode": "demo",
        "ensemble_complete": 1,
        "target_timestamp": 180,
        "market_regime": "trend",
    }]
    return {
        "schema_version": 1,
        "source": "forecast_monitor_read_only",
        "status": "available" if rows else "no_verified_rows",
        "generated_at_utc": "2026-12-15T00:00:00Z",
        "row_count": len(rows),
        "limit": 10000,
        "max_age_days": 365,
        "window_start_utc": "2025-12-15T00:00:00Z",
        "truncated": False,
        "rows": rows,
    }


def test_snapshot_download_creates_identifier_free_sqlite_copy(tmp_path, monkeypatch):
    payload = snapshot_payload()
    seen = {}

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self, _limit):
            return json.dumps(payload).encode()

    def fake_urlopen(request, timeout):
        seen["request"] = request
        seen["timeout"] = timeout
        return Response()

    monkeypatch.setenv("TSL_PUBLIC_EDGE_ALLOWED_HOSTS", "edge.example.test")
    monkeypatch.setattr(urllib.request, "build_opener", lambda *_args: type("Opener", (), {"open": staticmethod(fake_urlopen)})())
    output = tmp_path / "snapshot.sqlite3"
    result = fetch_forecast_snapshot(
        "https://edge.example.test/ai/supervisor/research-snapshot",
        "r" * 64, output,
    )

    assert result["row_count"] == 1
    assert result["max_age_days"] == 365
    assert result["window_start_utc"] == "2025-12-15T00:00:00Z"
    assert result["truncated"] is False
    assert seen["timeout"] == 30
    assert seen["request"].get_header("X-research-worker-token") == "r" * 64
    connection = sqlite3.connect(f"file:{output}?mode=ro", uri=True)
    try:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(forecast_observations)")}
        assert "account_mode" in columns
        assert "id" not in columns
        assert "source_key" not in columns
        row = connection.execute("SELECT account_mode,symbol,model FROM forecast_observations").fetchone()
        assert row == ("demo", "EURUSD", "chronos_2")
    finally:
        connection.close()


def test_snapshot_rejects_identifiers_and_untrusted_account_provenance():
    value = snapshot_payload()
    value["rows"][0]["account_id"] = "must-not-pass"
    with pytest.raises(ValueError, match="fields_invalid"):
        _validate_snapshot(value)

    value = snapshot_payload()
    value["rows"][0]["account_mode"] = "unknown"
    with pytest.raises(ValueError, match="account_mode_invalid"):
        _validate_snapshot(value)


def test_snapshot_metadata_requires_freshness_and_truncation_fields():
    value = snapshot_payload()
    value["truncated"] = True
    value["max_age_days"] = 90
    assert _validate_snapshot(value)[0]["symbol"] == "EURUSD"

    value = snapshot_payload()
    value["max_age_days"] = 0
    with pytest.raises(ValueError, match="max_age_invalid"):
        _validate_snapshot(value)


def test_snapshot_requires_https_and_bounded_worker_token(tmp_path, monkeypatch):
    row = snapshot_payload()["rows"]
    with pytest.raises(ValueError, match="https"):
        fetch_forecast_snapshot("http://edge.example.test/snapshot", "r" * 64, tmp_path / "bad.sqlite3")
    monkeypatch.setenv("TSL_PUBLIC_EDGE_ALLOWED_HOSTS", "edge.example.test")
    with pytest.raises(ValueError, match="32_to_128"):
        fetch_forecast_snapshot("https://edge.example.test/ai/supervisor/research-snapshot", "short", tmp_path / "bad.sqlite3")
    assert row[0]["account_mode"] == "demo"


def test_empty_snapshot_creates_an_empty_database(tmp_path, monkeypatch):
    payload = snapshot_payload([])
    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *_args): return None
        def read(self, _limit): return json.dumps(payload).encode()
    monkeypatch.setenv("TSL_PUBLIC_EDGE_ALLOWED_HOSTS", "edge.example.test")
    monkeypatch.setattr(urllib.request, "build_opener", lambda *_args: type("Opener", (), {"open": staticmethod(lambda *_args, **_kwargs: Response())})())
    output = tmp_path / "empty.sqlite3"
    result = fetch_forecast_snapshot("https://edge.example.test/ai/supervisor/research-snapshot", "s" * 40, output)
    assert result["status"] == "no_verified_rows"
    assert result["row_count"] == 0
