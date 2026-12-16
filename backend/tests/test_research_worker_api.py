from datetime import datetime, timezone
import sqlite3
import time

from fastapi.testclient import TestClient

import forecast_monitor
import main


def _record(mode: str, *, complete: bool = True, source_key: str):
    row = forecast_monitor.record_forecast(
        symbol="EURUSD", timeframe="5m", model="chronos_2",
        horizon_candles=1, origin_close=1.08, forecast_close=1.081,
        target_timestamp=1_800_000_000, market_regime="trend",
        source_key=source_key, account_mode=mode, ensemble_complete=complete,
    )
    if complete:
        forecast_monitor.resolve_forecast(row["id"], 1.082)
    return row


def test_research_snapshot_is_scoped_read_only_and_contains_no_identifiers(tmp_path, monkeypatch):
    worker_token = "test-research-worker-" + "w" * 40
    api_token = "test-api-token-" + "a" * 40
    admin_token = "test-admin-token-" + "d" * 40
    monkeypatch.setenv("TSL_RESEARCH_WORKER_TOKEN", worker_token)
    monkeypatch.setenv("TSL_API_TOKEN", api_token)
    monkeypatch.setenv("APP_CONFIG_TOKEN", admin_token)
    monkeypatch.setenv("TSL_LIVE_CONFIRMATION_TOKEN", "test-live-token-" + "l" * 40)
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "forecast.sqlite3"))
    forecast_monitor.initialize_store()
    _record("demo", source_key="demo:one")
    _record("real", source_key="real:one")
    stale = _record("demo", source_key="demo:stale")
    _record("demo", complete=False, source_key="demo:legacy")
    with sqlite3.connect(tmp_path / "forecast.sqlite3") as connection:
        connection.execute(
            "UPDATE forecast_observations SET resolved_at=? WHERE id=?",
            (int(time.time()) - 400 * 86400, stale["id"]),
        )

    with TestClient(main.app) as client:
        headers = {
            "Authorization": f"Bearer {api_token}",
            "X-Research-Worker-Token": worker_token,
        }
        response = client.get("/ai/supervisor/research-snapshot", headers=headers)
        assert response.status_code == 200
        payload = response.json()
        assert payload["row_count"] == 2
        assert {row["account_mode"] for row in payload["rows"]} == {"demo", "real"}
        assert all(row["ensemble_complete"] == 1 for row in payload["rows"])
        assert all("id" not in row and "source_key" not in row for row in payload["rows"])
        bounded = forecast_monitor.research_snapshot(limit=1, max_age_days=365)
        assert bounded["truncated"] is True
        assert bounded["max_age_days"] == 365
        assert bounded["window_start_utc"].endswith("Z")

        admin_only = client.get(
            "/ai/supervisor/research-snapshot",
            headers={"Authorization": f"Bearer {api_token}", "X-Admin-Token": admin_token},
        )
        assert admin_only.status_code == 401


def test_research_evidence_upload_accepts_only_the_scoped_worker_token(tmp_path, monkeypatch):
    worker_token = "test-research-worker-" + "w" * 40
    api_token = "test-api-token-" + "a" * 40
    admin_token = "test-admin-token-" + "d" * 40
    monkeypatch.setenv("TSL_RESEARCH_WORKER_TOKEN", worker_token)
    monkeypatch.setenv("TSL_API_TOKEN", api_token)
    monkeypatch.setenv("APP_CONFIG_TOKEN", admin_token)
    monkeypatch.setenv("TSL_RESEARCH_EVIDENCE_DB_PATH", str(tmp_path / "evidence.sqlite3"))
    bundle = {
        "schema_version": 1,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "source": "isolated_research_worker",
        "reports": {"forecast_benchmark": {"status": "no_verified_rows"}},
        "safety": {
            "raw_trades_included": False,
            "credentials_included": False,
            "orders_sent": False,
            "production_settings_changed": False,
            "holdout_used_for_tuning": False,
        },
    }

    with TestClient(main.app) as client:
        admin_only = client.post(
            "/ai/supervisor/research-evidence", json={"bundle": bundle},
            headers={"Authorization": f"Bearer {api_token}", "X-Admin-Token": admin_token},
        )
        assert admin_only.status_code == 401

        accepted = client.post(
            "/ai/supervisor/research-evidence", json={"bundle": bundle},
            headers={
                "Authorization": f"Bearer {api_token}",
                "X-Research-Worker-Token": worker_token,
            },
        )
        assert accepted.status_code == 200
        assert accepted.json()["status"] == "stored"


def test_research_worker_token_must_not_reuse_admin_api_or_live_tokens(monkeypatch):
    admin_token = "test-admin-token-" + "d" * 40
    api_token = "test-api-token-" + "a" * 40
    live_token = "test-live-token-" + "l" * 40
    monkeypatch.setenv("APP_CONFIG_TOKEN", admin_token)
    monkeypatch.setenv("TSL_ADMIN_TOKEN", admin_token)
    monkeypatch.setenv("TSL_LIVE_CONFIRMATION_TOKEN", live_token)

    for token in (admin_token, api_token, live_token):
        monkeypatch.setenv("TSL_API_TOKEN", api_token)
        monkeypatch.setenv("TSL_RESEARCH_WORKER_TOKEN", token)
        try:
            main._require_research_worker_token(token)
        except Exception as exc:
            assert getattr(exc, "status_code", None) == 503
        else:
            raise AssertionError("privileged token reuse must fail closed")


def test_research_snapshot_ignores_frames_the_catalog_dropped(tmp_path, monkeypatch):
    """Legacy 30m/4h rows stay in the journal; the snapshot must not hand them to the worker."""
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "forecast.sqlite3"))
    forecast_monitor.initialize_store()
    _record("demo", source_key="demo:keep")
    dropped = _record("demo", source_key="demo:dropped")
    with sqlite3.connect(tmp_path / "forecast.sqlite3") as connection:
        connection.execute(
            "UPDATE forecast_observations SET timeframe='30m' WHERE id=?", (dropped["id"],))
    snapshot = forecast_monitor.research_snapshot(limit=100, max_age_days=365)
    frames = {row["timeframe"] for row in snapshot["rows"]}
    assert "30m" not in frames
    assert "5m" in frames
