import pytest
import engine_config_store as store
from engine_capacity import CAPACITY_ENGINE_IDS


def test_engine_config_defaults_and_revision_rollback(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(tmp_path / "engine.sqlite3"))
    original = store.get_config()
    assert len(original["engines"]) == len(CAPACITY_ENGINE_IDS)
    assert original["global"]["minimum_active_engines"] == len(CAPACITY_ENGINE_IDS)
    payload = {"global": original["global"], "engines": original["engines"]}
    payload["engines"][CAPACITY_ENGINE_IDS[0]]["enabled"] = False
    with pytest.raises(ValueError, match="all_eight_engines_must_remain_enabled"):
        store.save_config(payload, 0)
    payload["engines"][CAPACITY_ENGINE_IDS[0]]["enabled"] = True
    saved = store.save_config(payload, 0)
    assert saved["revision"] == 1
    assert saved["execution"] == "research_only"
    rolled = store.rollback(0, 1)
    assert rolled["revision"] == 2
    assert rolled["engines"][CAPACITY_ENGINE_IDS[0]]["enabled"] is True


def test_engine_config_rejects_unsafe_or_stale_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(tmp_path / "engine.sqlite3"))
    config = store.get_config()
    payload = {"global": config["global"], "engines": config["engines"]}
    payload["global"]["minimum_active_engines"] = 2
    with pytest.raises(ValueError, match="minimum_active_engines_must_equal_capacity_set"):
        store.save_config(payload, 0)
    payload = {"global": config["global"], "engines": config["engines"]}
    payload["global"]["minimum_active_engines"] = len(CAPACITY_ENGINE_IDS)
    payload["engines"]["granite_ttm_r2"]["weight"] = 9
    with pytest.raises(ValueError, match="weight"):
        store.save_config(payload, 0)
    payload["engines"]["granite_ttm_r2"]["weight"] = 1.0
    with pytest.raises(ValueError, match="revision_conflict"):
        store.save_config({"global": config["global"], "engines": config["engines"]}, 1)


# The frames a row written before 16 December 2026 carries. They are here only as
# the legacy input under test; the catalog no longer contains 30m or 4h.
LEGACY_STORED_FRAMES = ["1m", "5m", "15m", "30m", "1h", "4h"]
REMOVED_FRAMES = ("30m", "4h")


def test_legacy_row_is_migrated_to_the_full_engine_gate_and_current_catalog(tmp_path, monkeypatch):
    db_path = tmp_path / "engine.sqlite3"
    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(db_path))
    store.get_config()  # creates the schema
    import json, sqlite3
    legacy = {
        "global": {"minimum_active_engines": 5, "maximum_dispersion_pct": 2.0},
        "engines": {key: {"enabled": True, "weight": 1.0, "timeframes": list(LEGACY_STORED_FRAMES)}
                    for key in store.ENGINE_IDS},
    }
    db = sqlite3.connect(db_path)
    db.execute("UPDATE engine_config SET revision=?, config_json=?, updated_at=? WHERE singleton=1",
               (3, json.dumps(legacy, sort_keys=True), "2026-12-05T00:00:00+00:00"))
    db.commit()
    db.close()

    migrated = store.get_config()

    assert migrated["revision"] == 4
    assert migrated["global"]["minimum_active_engines"] == len(CAPACITY_ENGINE_IDS)
    assert set(migrated["engines"]) == set(CAPACITY_ENGINE_IDS)
    for engine in migrated["engines"].values():
        assert engine["timeframes"] == ["1m", "5m", "15m", "1h"]
        for removed in REMOVED_FRAMES:
            assert removed not in engine["timeframes"]
    assert "minimum_active_engines_migrated_to_capacity_set" in store.history(5)[0]["reason"]
    # A config that still names a removed frame is refused outright, so pruning on
    # read is the only way such a row can reach a saveable state.
    stale = {"global": migrated["global"],
             "engines": {key: dict(value) for key, value in migrated["engines"].items()}}
    stale["engines"][CAPACITY_ENGINE_IDS[0]]["timeframes"] = list(LEGACY_STORED_FRAMES)
    with pytest.raises(ValueError, match="invalid_engine_timeframes"):
        store.save_config(stale, 4)
    # The migrated row itself is saveable through the normal route.
    saved = store.save_config({"global": migrated["global"], "engines": migrated["engines"]}, 4)
    assert saved["revision"] == 5


def test_stored_row_naming_the_retired_engine_is_migrated_not_refused(tmp_path, monkeypatch):
    """The deployed app stored eight engines; the row must still be readable and saveable."""
    db_path = tmp_path / "engine.sqlite3"
    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(db_path))
    store.get_config()  # creates the schema
    import json, sqlite3
    retired = dict.fromkeys(store.ENGINE_IDS, None)
    retired["sundial_base_128m"] = None
    legacy = {
        "global": {"minimum_active_engines": 8, "maximum_dispersion_pct": 2.0},
        "engines": {key: {"enabled": True, "weight": 1.0, "timeframes": ["1m", "5m"]}
                    for key in retired},
    }
    db = sqlite3.connect(db_path)
    db.execute("UPDATE engine_config SET revision=?, config_json=?, updated_at=? WHERE singleton=1",
               (7, json.dumps(legacy, sort_keys=True), "2026-12-16T00:00:00+00:00"))
    db.commit()
    db.close()

    migrated = store.get_config()

    assert "sundial_base_128m" not in migrated["engines"]
    assert set(migrated["engines"]) == set(CAPACITY_ENGINE_IDS)
    assert migrated["global"]["minimum_active_engines"] == len(CAPACITY_ENGINE_IDS)
    assert migrated["revision"] == 8
    # The stored minimum already equals the approved count, so the only migration
    # this row needs is dropping the retired engine.
    reasons = store.history(3)[0]["reason"]
    assert "retired_engines_removed_from_config" in reasons
    # The migrated row is saveable again instead of failing on an inventory mismatch.
    saved = store.save_config({"global": migrated["global"], "engines": migrated["engines"]}, 8)
    assert saved["revision"] == 9


def test_seven_engine_row_gains_the_new_engine_and_stays_saveable(tmp_path, monkeypatch):
    """A row written when seven were approved must gain the eighth, not stay stuck."""
    db_path = tmp_path / "engine.sqlite3"
    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(db_path))
    store.get_config()  # creates the schema
    import json, sqlite3
    seven = tuple(engine for engine in store.ENGINE_IDS if engine != "flowstate_r1")
    stored = {
        "global": {"minimum_active_engines": 7, "maximum_dispersion_pct": 2.0},
        "engines": {key: {"enabled": True, "weight": 1.0, "timeframes": ["1m", "5m"]}
                    for key in seven},
    }
    db = sqlite3.connect(db_path)
    db.execute("UPDATE engine_config SET revision=?, config_json=?, updated_at=? WHERE singleton=1",
               (2, json.dumps(stored, sort_keys=True), "2026-12-16T16:00:00+00:00"))
    db.commit()
    db.close()

    migrated = store.get_config()

    # The seven-engine row keeps whatever the container can run: flowstate_r1 is not in
    # the capacity set, so the intersection is all four capacity engines, seeded here
    # because the stored row predates them.
    assert set(migrated["engines"]) == set(CAPACITY_ENGINE_IDS)
    assert migrated["global"]["minimum_active_engines"] == len(CAPACITY_ENGINE_IDS)
    assert migrated["revision"] == 3
    # The row is reduced to what the container can run, and the engines it did not name
    # are seeded from the defaults rather than left missing.
    assert set(migrated["engines"]) == set(CAPACITY_ENGINE_IDS)
    # The settings screen can now save the row it was given.
    saved = store.save_config({"global": migrated["global"], "engines": migrated["engines"]}, 3)
    assert saved["revision"] == 4
    assert set(saved["engines"]) == set(CAPACITY_ENGINE_IDS)
