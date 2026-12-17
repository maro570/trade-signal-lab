"""The cycle watches what the broker holds, and closes it through the journal path."""
import position_manager as pm
import main


class _Client:
    def __init__(self, positions):
        self._positions = positions

    def read_snapshot(self):
        return {"positions": self._positions}


def _patch_cycle(monkeypatch, tmp_path, positions):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path))
    import candle_cache
    candle_cache.reset_shared()
    # The manager's own store is isolated for the test.
    import position_manager as manager
    monkeypatch.setattr(manager, "_db", lambda path=None: _manager_db(tmp_path))
    monkeypatch.setattr(main, "_auto_live_candles",
                        lambda *a, **k: [{"timestamp": 1, "high": 1.1002, "low": 1.0998, "close": 1.1000}])
    return _Client(positions)


def _manager_db(tmp_path):
    import sqlite3
    from pathlib import Path
    target = Path(tmp_path) / "managed.sqlite3"
    con = sqlite3.connect(target, timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute(pm.SCHEMA)
    return con


def test_a_position_the_broker_holds_is_registered_and_watched(tmp_path, monkeypatch):
    client = _patch_cycle(monkeypatch, tmp_path, [{
        "position_id": "12345", "instrument": "EURUSD", "direction": "BUY",
        "price": 1.1000, "stop_loss": 1.0980, "take_profit": 1.1040}])
    closes = []
    monkeypatch.setattr(main, "_position_supervisor_close",
                        lambda client, mode, position, reason: closes.append(reason))
    report = main._position_supervisor_pass(client, "demo", "5m")
    assert report["registered"] == ["12345"]
    assert report["held"] == ["12345"]
    assert closes == []


def test_a_position_reaching_its_target_is_closed_by_the_cycle(tmp_path, monkeypatch):
    client = _patch_cycle(monkeypatch, tmp_path, [{
        "position_id": "67890", "instrument": "EURUSD", "direction": "BUY",
        "price": 1.1000, "stop_loss": 1.0980, "take_profit": 1.1001}])
    closes = []
    monkeypatch.setattr(main, "_position_supervisor_close",
                        lambda client, mode, position, reason: closes.append((position["position_id"], reason)))
    report = main._position_supervisor_pass(client, "demo", "5m")
    assert report["registered"] == ["67890"]
    assert report["closed"] == [{"position_id": "67890", "reason": "target"}]
    assert closes == [("67890", "target")]
    assert pm.open_positions(_manager_db(tmp_path)) == []


def test_the_same_position_is_not_registered_twice(tmp_path, monkeypatch):
    client = _patch_cycle(monkeypatch, tmp_path, [{
        "position_id": "111", "instrument": "EURUSD", "direction": "BUY",
        "price": 1.1000, "stop_loss": 1.0980, "take_profit": 1.2000}])
    monkeypatch.setattr(main, "_position_supervisor_close", lambda *a, **k: None)
    first = main._position_supervisor_pass(client, "demo", "5m")
    second = main._position_supervisor_pass(client, "demo", "5m")
    assert first["registered"] == ["111"]
    assert second["registered"] == []
