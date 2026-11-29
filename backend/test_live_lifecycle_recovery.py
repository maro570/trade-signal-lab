import auto_live
import main


def test_lifecycle_recovers_pending_real_operation_and_snapshots_positions(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    auto_live.set_state(armed="1", account_mode="real")
    monkeypatch.setattr(main, "unresolved_requests", lambda limit=100: [{
        "idempotency_key": "real:open-001", "operation_id": "12345",
        "status": "accepted", "action": "open",
    }])
    updates = []
    monkeypatch.setattr(main, "update_request",
                        lambda key, status, operation_id=None, detail=None:
                        updates.append((key, status, operation_id)))
    class FakeReadClient:
        @classmethod
        def from_profile(cls, mode):
            assert mode == "real"
            return cls()
        def read_operation_status(self, operation_id):
            return {"operation_id": operation_id, "status": "confirmed"}
        def read_snapshot(self):
            return {"positions": [{
                "position_id": "9001", "stop_loss_price": "1.09000",
                "take_profit_price": "1.12000",
            }]}
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    result = main._reconcile_live_lifecycle()
    assert result["status"] == "healthy"
    assert result["operations_reconciled"] == 1
    assert result["positions"] == 1
    assert updates == [("real:open-001", "confirmed", "12345")]
    assert auto_live.get_state()["lifecycle_status"] == "healthy"


def test_lifecycle_halts_when_open_position_has_no_broker_protection(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    auto_live.set_state(armed="1", account_mode="real")
    monkeypatch.setattr(main, "unresolved_requests", lambda limit=100: [])
    class FakeReadClient:
        @classmethod
        def from_profile(cls, mode):
            return cls()
        def read_snapshot(self):
            return {"positions": [{"position_id": "9002", "stop_loss_price": None,
                                   "take_profit_price": "1.12000"}]}
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    import pytest
    with pytest.raises(ValueError, match="open_position_missing_broker_side_sl_tp"):
        main._reconcile_live_lifecycle()
    state = auto_live.get_state()
    assert state["armed"] == "0"
    assert state["lifecycle_status"] == "degraded"



def test_lifecycle_halts_when_broker_protection_is_non_finite(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    auto_live.set_state(armed="1", account_mode="real")
    monkeypatch.setattr(main, "unresolved_requests", lambda limit=100: [])
    class FakeReadClient:
        @classmethod
        def from_profile(cls, mode):
            assert mode == "real"
            return cls()
        def read_snapshot(self):
            return {"positions": [{"position_id": "9003", "stop_loss_price": "NaN",
                                   "take_profit_price": "1.12000"}]}
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    import pytest
    with pytest.raises(ValueError, match="open_position_missing_broker_side_sl_tp"):
        main._reconcile_live_lifecycle()
    state = auto_live.get_state()
    assert state["armed"] == "0"
    assert state["lifecycle_status"] == "degraded"


def test_lifecycle_halts_when_stop_and_target_are_identical(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    auto_live.set_state(armed="1", account_mode="real")
    monkeypatch.setattr(main, "unresolved_requests", lambda limit=100: [])
    class FakeReadClient:
        @classmethod
        def from_profile(cls, mode):
            return cls()
        def read_snapshot(self):
            return {"positions": [{"position_id": "9004", "stop_loss_price": "1.10000",
                                   "take_profit_price": "1.10000"}]}
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    import pytest
    with pytest.raises(ValueError, match="open_position_missing_broker_side_sl_tp"):
        main._reconcile_live_lifecycle()
    assert auto_live.get_state()["armed"] == "0"
