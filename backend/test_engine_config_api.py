from fastapi.testclient import TestClient
import main
import engine_config_store
from engine_capacity import CAPACITY_ENGINE_IDS


def test_engine_control_api_requires_admin_and_supports_rollback(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(tmp_path / "engines.sqlite3"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "e" * 40)
    client = TestClient(main.app)
    assert client.get("/research/engine-config").status_code == 403
    headers = {"X-Admin-Token": "e" * 40}
    config = client.get("/research/engine-config", headers=headers).json()
    payload = {"global": config["global"], "engines": config["engines"]}
    payload["engines"][CAPACITY_ENGINE_IDS[0]]["weight"] = 1.5
    saved = client.put("/research/engine-config", headers=headers,
        json={**payload, "expected_revision": 0})
    assert saved.status_code == 200
    assert saved.json()["revision"] == 1
    assert saved.json()["engines"][CAPACITY_ENGINE_IDS[0]]["weight"] == 1.5
    rolled = client.post("/research/engine-config/rollback", headers=headers,
        json={"revision": 0, "expected_revision": 1})
    assert rolled.status_code == 200
    assert rolled.json()["revision"] == 2
    assert rolled.json()["engines"][CAPACITY_ENGINE_IDS[0]]["weight"] == 1.0
    assert all(item["enabled"] is True for item in rolled.json()["engines"].values())


def test_engine_control_store_revision_conflict_is_not_silently_overwritten(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(tmp_path / "engines.sqlite3"))
    config = engine_config_store.get_config()
    payload = {"global": config["global"], "engines": config["engines"]}
    engine_config_store.save_config(payload, 0)
    try:
        engine_config_store.save_config(payload, 0)
    except ValueError as exc:
        assert "revision_conflict" in str(exc)
    else:
        raise AssertionError("stale engine configuration must be rejected")


def test_engine_config_api_rejects_disabling_required_engine(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(tmp_path / "engines-disabled.sqlite3"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "d" * 40)
    client = TestClient(main.app)
    headers = {"X-Admin-Token": "d" * 40}
    config = client.get("/research/engine-config", headers=headers).json()
    payload = {"global": config["global"], "engines": config["engines"]}
    payload["engines"][CAPACITY_ENGINE_IDS[0]]["enabled"] = False
    saved = client.put("/research/engine-config", headers=headers,
        json={**payload, "expected_revision": 0})
    assert saved.status_code == 422
    unchanged = client.get("/research/engine-config", headers=headers).json()
    assert unchanged["revision"] == 0
    assert unchanged["engines"][CAPACITY_ENGINE_IDS[0]]["enabled"] is True


def test_engine_config_api_rejects_zero_weight_for_required_engine(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(tmp_path / "engines-zero-weight.sqlite3"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "z" * 40)
    client = TestClient(main.app)
    headers = {"X-Admin-Token": "z" * 40}
    config = client.get("/research/engine-config", headers=headers).json()
    payload = {"global": config["global"], "engines": config["engines"]}
    payload["engines"][CAPACITY_ENGINE_IDS[0]]["weight"] = 0.0
    saved = client.put("/research/engine-config", headers=headers,
        json={**payload, "expected_revision": 0})
    assert saved.status_code == 422
    unchanged = client.get("/research/engine-config", headers=headers).json()
    assert unchanged["revision"] == 0
    assert unchanged["engines"][CAPACITY_ENGINE_IDS[0]]["weight"] == 1.0
