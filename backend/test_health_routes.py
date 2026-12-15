def test_health_exposes_safe_build_and_journal_diagnostics(monkeypatch, tmp_path):
    import main
    from fastapi.testclient import TestClient

    monkeypatch.setenv("TSL_GIT_COMMIT", "test-commit-123")
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "journal.sqlite3"))
    payload = TestClient(main.app).get("/health").json()

    assert payload["status"] == "ok"
    assert payload["version"]
    assert payload["git_commit"] == "test-commit-123"
    assert payload["started_at"]
    assert payload["uptime_seconds"] >= 0
    assert payload["journal"]["path"] == "outside_allowed_data_root"
    assert payload["journal"]["writable"] is False
    assert payload["last_reconciliation"] == {"demo": "not_reported", "real": "not_reported"}
