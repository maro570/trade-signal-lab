def test_container_docker_defaults_do_not_claim_sqlite_persistence(monkeypatch):
    import main

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("TSL_JOURNAL_PERSISTENT", raising=False)

    status = main.deployment_status()
    assert status["journal"]["backend"] == "sqlite"
    assert status["journal"]["persistent_storage_claimed"] is False
    assert status["journal"]["warning"]
