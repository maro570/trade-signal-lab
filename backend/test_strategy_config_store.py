import pytest
import strategy_config_store as store


def test_strategy_config_defaults_are_safe_and_complete(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_STRATEGY_CONFIG_DB_PATH", str(tmp_path / "config.sqlite3"))
    config = store.get_config()
    assert len(config["strategies"]) == 6
    assert config["execution"] == "research_only"
    assert config["live_eligible"] is False
    assert config["revision"] == 0


def test_strategy_config_revision_history_and_rollback(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_STRATEGY_CONFIG_DB_PATH", str(tmp_path / "config.sqlite3"))
    original = store.get_config()
    payload = {"global": original["global"], "strategies": original["strategies"]}
    payload["strategies"]["donchian_atr_breakout"]["enabled"] = False
    saved = store.save_config(payload, expected_revision=0, reason="disable breakout")
    assert saved["revision"] == 1
    assert saved["strategies"]["donchian_atr_breakout"]["enabled"] is False
    rolled = store.rollback(0, expected_revision=1)
    assert rolled["revision"] == 2
    assert rolled["strategies"]["donchian_atr_breakout"]["enabled"] is True
    assert [x["revision"] for x in store.history()] == [2, 1, 0]


def test_strategy_config_rejects_stale_revision_and_invalid_weight(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_STRATEGY_CONFIG_DB_PATH", str(tmp_path / "config.sqlite3"))
    config = store.get_config()
    payload = {"global": config["global"], "strategies": config["strategies"]}
    with pytest.raises(ValueError, match="revision_conflict"):
        store.save_config(payload, expected_revision=2)
    payload["strategies"]["macd_roc_momentum"]["weight"] = 99
    with pytest.raises(ValueError, match="weight"):
        store.save_config(payload, expected_revision=0)


def test_strategy_config_rejects_unknown_strategy_or_market(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_STRATEGY_CONFIG_DB_PATH", str(tmp_path / "config.sqlite3"))
    config = store.get_config()
    payload = {"global": config["global"], "strategies": config["strategies"]}
    payload["strategies"]["unexpected"] = {}
    with pytest.raises(ValueError, match="all_six"):
        store.save_config(payload, expected_revision=0)
    payload["strategies"].pop("unexpected")
    payload["strategies"]["ema_directional_efficiency_trend"]["markets"] = ["unknown"]
    payload["strategies"]["ema_directional_efficiency_trend"]["markets"] = ["unknown"]
    with pytest.raises(ValueError, match="markets"):
        store.save_config(payload, expected_revision=0)
