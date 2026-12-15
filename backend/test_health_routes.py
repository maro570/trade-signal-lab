def test_health_exposes_safe_build_and_journal_diagnostics(monkeypatch, tmp_path):
    import main
    from fastapi.testclient import TestClient

    monkeypatch.setenv("TSL_GIT_COMMIT", "test-commit-123")
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "journal.sqlite3"))
    monkeypatch.setattr(main.auto_live, "get_state", lambda mode: {
        "lifecycle_status": "healthy" if mode == "demo" else "not_configured",
        "lifecycle_last_check_at": "2026-12-15T15:00:00+00:00" if mode == "demo" else "",
        "lifecycle_positions_count": "0",
        "lifecycle_last_error": "AUTH_INVALID_SIGNATURE:private-detail" if mode == "real" else "",
    })
    payload = TestClient(main.app).get("/health").json()

    assert payload["status"] == "ok"
    assert payload["version"]
    assert payload["git_commit"] == "test-commit-123"
    assert payload["started_at"]
    assert payload["uptime_seconds"] >= 0
    assert payload["journal"]["path"] == "outside_allowed_data_root"
    assert payload["journal"]["writable"] is False
    assert payload["last_reconciliation"]["demo"]["status"] == "healthy"
    assert payload["last_reconciliation"]["demo"]["last_check_at"] == "2026-12-15T15:00:00+00:00"
    assert payload["last_reconciliation"]["demo"]["open_positions_observed"] == 0
    assert payload["last_reconciliation"]["real"]["status"] == "not_configured"
    assert payload["last_reconciliation"]["real"]["last_error_present"] is True
    assert payload["last_reconciliation"]["real"]["last_error_type"] == "AUTH_INVALID_SIGNATURE"
    assert "private-detail" not in str(payload["last_reconciliation"])
