import pytest
import engine_config_store as store


def test_engine_config_defaults_and_revision_rollback(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(tmp_path / "engine.sqlite3"))
    original = store.get_config()
    assert len(original["engines"]) == 8
    assert original["global"]["minimum_active_engines"] == 8
    payload = {"global": original["global"], "engines": original["engines"]}
    payload["engines"]["chronos_2"]["enabled"] = False
    with pytest.raises(ValueError, match="all_eight_engines_must_remain_enabled"):
        store.save_config(payload, 0)
    payload["engines"]["chronos_2"]["enabled"] = True
    saved = store.save_config(payload, 0)
    assert saved["revision"] == 1
    assert saved["execution"] == "research_only"
    rolled = store.rollback(0, 1)
    assert rolled["revision"] == 2
    assert rolled["engines"]["chronos_2"]["enabled"] is True


def test_engine_config_rejects_unsafe_or_stale_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(tmp_path / "engine.sqlite3"))
    config = store.get_config()
    payload = {"global": config["global"], "engines": config["engines"]}
    payload["global"]["minimum_active_engines"] = 2
    with pytest.raises(ValueError, match="minimum_active_engines_must_equal_8"):
        store.save_config(payload, 0)
    payload = {"global": config["global"], "engines": config["engines"]}
    payload["global"]["minimum_active_engines"] = 8
    payload["engines"]["tirex"]["weight"] = 9
    with pytest.raises(ValueError, match="weight"):
        store.save_config(payload, 0)
    payload["engines"]["tirex"]["weight"] = 1.0
    with pytest.raises(ValueError, match="revision_conflict"):
        store.save_config({"global": config["global"], "engines": config["engines"]}, 1)
