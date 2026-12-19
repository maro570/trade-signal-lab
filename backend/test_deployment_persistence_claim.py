def test_container_docker_defaults_do_not_claim_sqlite_persistence(monkeypatch):
    import main

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("TSL_JOURNAL_PERSISTENT", raising=False)

    status = main.deployment_status()
    assert status["journal"]["backend"] == "sqlite"
    assert status["journal"]["persistent_storage_claimed"] is False
    assert status["journal"]["warning"]

def test_research_database_url_does_not_authorize_live_execution_journal(monkeypatch):
    import main

    monkeypatch.setenv("DATABASE_URL", "postgresql://user:secret@db.example:5432/research")
    monkeypatch.setenv("LIVE_TRADING_DEMO_ENABLED", "true")
    monkeypatch.setenv("LIVE_AUTO_DEMO_ENABLED", "true")
    monkeypatch.setenv("LIVE_AUTO_ENGINE_READY", "true")
    monkeypatch.setenv("TSL_JOURNAL_PERSISTENT", "false")
    import engine_runtime
    monkeypatch.setattr(engine_runtime, "availability", lambda: {
        "engine_id": "chronos_3_mini", "available": True, "missing": []
    })
    assert main._live_execution_journal_persistent() is False
    assert "journal storage is not confirmed" in main._auto_live_flags("demo")


def test_manual_open_is_blocked_without_durable_execution_journal(monkeypatch):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("APP_CONFIG_TOKEN", "x" * 40)
    monkeypatch.setenv("LIVE_TRADING_REAL_ENABLED", "true")
    monkeypatch.delenv("TSL_JOURNAL_PERSISTENT", raising=False)
    response = TestClient(main.app).post(
        "/exness/live/open-position?account_mode=real",
        headers={"X-Live-Trade-Confirm": "x" * 40},
        json={
            "instrument": "EURUSD",
            "side": "buy",
            "volume": "0.01",
            "stop_loss_price": "1.08000",
            "take_profit_price": "1.09000",
            "idempotency_key": "persist-check-001",
        },
    )
    assert response.status_code == 423
    assert "journal storage is not confirmed" in response.json()["detail"]
