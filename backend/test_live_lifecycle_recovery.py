import pytest
import auto_live
import main


@pytest.fixture(autouse=True)
def configured_profiles_for_lifecycle_tests(monkeypatch):
    # These tests exercise reconciliation after profile selection; unconfigured-profile
    # behavior is covered explicitly by the two tests that override this status.
    monkeypatch.setattr(main, "exness_profile_status", lambda: {
        "demo": {"configured": True}, "real": {"configured": True}
    })


def test_lifecycle_skips_unconfigured_profile_without_broker_request(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    auto_live.select_account("real")
    auto_live.set_state(armed="0")
    monkeypatch.setattr(main, "unresolved_requests", lambda limit=100: [])
    monkeypatch.setattr(main, "exness_profile_status", lambda: {
        "demo": {"configured": True}, "real": {"configured": False}
    })

    class NoBrokerCall:
        @classmethod
        def from_profile(cls, mode):
            raise AssertionError("unconfigured profile must not contact Exness")

    monkeypatch.setattr(main, "ExnessReadOnlyClient", NoBrokerCall)
    result = main._reconcile_live_lifecycle(force=True)
    assert result["status"] == "not_configured"
    assert result["positions"] is None
    assert auto_live.get_state("real")["lifecycle_status"] == "not_configured"


def test_lifecycle_halts_armed_unconfigured_profile_without_broker_request(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    auto_live.select_account("real")
    auto_live.set_state(armed="1")
    monkeypatch.setattr(main, "unresolved_requests", lambda limit=100: [])
    monkeypatch.setattr(main, "exness_profile_status", lambda: {
        "demo": {"configured": True}, "real": {"configured": False}
    })

    class NoBrokerCall:
        @classmethod
        def from_profile(cls, mode):
            raise AssertionError("unconfigured profile must not contact Exness")

    monkeypatch.setattr(main, "ExnessReadOnlyClient", NoBrokerCall)
    result = main._reconcile_live_lifecycle(force=True)
    assert result["status"] == "not_configured"
    state = auto_live.get_state()
    assert state["armed"] == "0"
    assert state["lifecycle_status"] == "not_configured"


def test_lifecycle_recovers_pending_real_operation_and_snapshots_positions(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    auto_live.select_account("real")
    auto_live.set_state(armed="1")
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
            return {"operation_id": operation_id, "client_request_id": "open-001", "status": "confirmed"}
        def read_snapshot(self):
            return {"orders": [{"order_type": "sltp", "state": "placed",
                                  "position_id": "9001", "stop_loss_price": "1.09000",
                                  "take_profit_price": "1.12000"}],
                    "positions": [{"position_id": "9001", "direction": "buy",
                                   "open_price": "1.10000", "volume": "0.01"}]}
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    result = main._reconcile_live_lifecycle()
    assert result["status"] == "healthy"
    assert result["operations_reconciled"] == 1
    assert result["positions"] == 1
    assert updates == [("real:open-001", "confirmed", "12345")]
    assert auto_live.get_state()["lifecycle_status"] == "healthy"


def test_lifecycle_halts_when_open_position_has_no_broker_protection(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    auto_live.select_account("real")
    auto_live.set_state(armed="1")
    monkeypatch.setattr(main, "unresolved_requests", lambda limit=100: [])
    class FakeReadClient:
        @classmethod
        def from_profile(cls, mode):
            return cls()
        def read_snapshot(self):
            return {"orders": [], "positions": [{"position_id": "9002", "direction": "buy",
                                   "open_price": "1.10000", "volume": "0.01"}]}
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    import pytest
    with pytest.raises(ValueError, match="open_position_missing_broker_side_sl_tp"):
        main._reconcile_live_lifecycle()
    state = auto_live.get_state()
    assert state["armed"] == "0"
    assert state["lifecycle_status"] == "degraded"



def test_lifecycle_halts_when_broker_protection_is_non_finite(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    auto_live.select_account("real")
    auto_live.set_state(armed="1")
    monkeypatch.setattr(main, "unresolved_requests", lambda limit=100: [])
    class FakeReadClient:
        @classmethod
        def from_profile(cls, mode):
            assert mode == "real"
            return cls()
        def read_snapshot(self):
            return {"orders": [{"order_type": "sltp", "state": "placed",
                                  "position_id": "9003", "stop_loss_price": "NaN",
                                  "take_profit_price": "1.12000"}],
                    "positions": [{"position_id": "9003", "direction": "buy",
                                   "open_price": "1.10000"}]}
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    import pytest
    with pytest.raises(ValueError, match="open_position_missing_broker_side_sl_tp"):
        main._reconcile_live_lifecycle()
    state = auto_live.get_state()
    assert state["armed"] == "0"
    assert state["lifecycle_status"] == "degraded"


def test_lifecycle_halts_when_stop_and_target_are_identical(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    auto_live.select_account("real")
    auto_live.set_state(armed="1")
    monkeypatch.setattr(main, "unresolved_requests", lambda limit=100: [])
    class FakeReadClient:
        @classmethod
        def from_profile(cls, mode):
            return cls()
        def read_snapshot(self):
            return {"orders": [{"order_type": "sltp", "state": "placed",
                                  "position_id": "9004", "stop_loss_price": "1.10000",
                                  "take_profit_price": "1.10000"}],
                    "positions": [{"position_id": "9004", "direction": "buy",
                                   "open_price": "1.10000"}]}
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    import pytest
    with pytest.raises(ValueError, match="open_position_missing_broker_side_sl_tp"):
        main._reconcile_live_lifecycle()
    assert auto_live.get_state()["armed"] == "0"



def test_lifecycle_rejects_unrecognized_success_status(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    auto_live.select_account("real")
    auto_live.set_state(armed="1")
    monkeypatch.setattr(main, "unresolved_requests", lambda limit=100: [{
        "idempotency_key": "real:open-005", "operation_id": "12349",
        "status": "pending", "action": "open",
    }])
    updates = []
    monkeypatch.setattr(main, "update_request",
                        lambda key, status, operation_id=None, detail=None:
                        updates.append((key, status, operation_id, detail)))
    class FakeReadClient:
        @classmethod
        def from_profile(cls, mode):
            return cls()
        def read_operation_status(self, operation_id):
            return {"operation_id": operation_id, "client_request_id": "open-005", "status": "success"}
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    import pytest
    with pytest.raises(ValueError, match="broker_operation_status_unrecognized"):
        main._reconcile_live_lifecycle()
    assert updates[0][1] == "unknown"
    assert auto_live.get_state()["armed"] == "0"


def test_lifecycle_rejects_operation_id_correlation_mismatch(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    auto_live.select_account("real")
    auto_live.set_state(armed="1")
    monkeypatch.setattr(main, "unresolved_requests", lambda limit=100: [{
        "idempotency_key": "real:open-006", "operation_id": "12350",
        "status": "pending", "action": "open",
    }])
    updates = []
    monkeypatch.setattr(main, "update_request",
                        lambda key, status, operation_id=None, detail=None:
                        updates.append((key, status, operation_id, detail)))
    class FakeReadClient:
        @classmethod
        def from_profile(cls, mode):
            return cls()
        def read_operation_status(self, operation_id):
            return {"operation_id": "99999", "status": "confirmed"}
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    import pytest
    with pytest.raises(ValueError, match="broker_operation_id_correlation_mismatch"):
        main._reconcile_live_lifecycle()
    assert updates[0][1] == "unknown"
    assert auto_live.get_state()["armed"] == "0"


def test_lifecycle_rejects_client_request_id_correlation_mismatch(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    auto_live.select_account("real")
    auto_live.set_state(armed="1")
    monkeypatch.setattr(main, "unresolved_requests", lambda limit=100: [{
        "idempotency_key": "real:open-007", "operation_id": "12351",
        "status": "pending", "action": "open",
    }])
    updates = []
    monkeypatch.setattr(main, "update_request",
                        lambda key, status, operation_id=None, detail=None:
                        updates.append((key, status, operation_id, detail)))
    class FakeReadClient:
        @classmethod
        def from_profile(cls, mode):
            return cls()
        def read_operation_status(self, operation_id):
            return {"operation_id": operation_id, "client_request_id": "other", "status": "confirmed"}
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    import pytest
    with pytest.raises(ValueError, match="broker_client_request_id_correlation_mismatch"):
        main._reconcile_live_lifecycle()
    assert updates[0][1] == "unknown"
    assert auto_live.get_state()["armed"] == "0"



def test_lifecycle_halts_when_sltp_levels_are_on_wrong_side(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    auto_live.select_account("real")
    auto_live.set_state(armed="1")
    monkeypatch.setattr(main, "unresolved_requests", lambda limit=100: [])
    class FakeReadClient:
        @classmethod
        def from_profile(cls, mode):
            return cls()
        def read_snapshot(self):
            return {"orders": [{"order_type": "sltp", "state": "placed",
                                "position_id": "9008", "stop_loss_price": "1.11000",
                                "take_profit_price": "1.09000"}],
                    "positions": [{"position_id": "9008", "direction": "buy",
                                   "open_price": "1.10000"}]}
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    import pytest
    with pytest.raises(ValueError, match="open_position_missing_broker_side_sl_tp"):
        main._reconcile_live_lifecycle()
    assert auto_live.get_state()["armed"] == "0"



def test_lifecycle_rejects_missing_client_request_id(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    auto_live.select_account("real")
    auto_live.set_state(armed="1")
    monkeypatch.setattr(main, "unresolved_requests", lambda limit=100: [{
        "idempotency_key": "real:open-008", "operation_id": "12352",
        "status": "pending", "action": "open",
    }])
    updates = []
    monkeypatch.setattr(main, "update_request",
                        lambda key, status, operation_id=None, detail=None:
                        updates.append((key, status, operation_id, detail)))
    class FakeReadClient:
        @classmethod
        def from_profile(cls, mode):
            return cls()
        def read_operation_status(self, operation_id):
            return {"operation_id": operation_id, "status": "confirmed"}
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    import pytest
    with pytest.raises(ValueError, match="broker_client_request_id_correlation_mismatch"):
        main._reconcile_live_lifecycle()
    assert updates[0][1] == "unknown"
    assert auto_live.get_state()["armed"] == "0"



def test_lifecycle_reports_pending_operation_without_calling_it_reconciled(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    auto_live.select_account("real")
    auto_live.set_state(armed="1")
    monkeypatch.setattr(main, "unresolved_requests", lambda limit=100: [{
        "idempotency_key": "real:open-009", "operation_id": "12353",
        "status": "pending", "action": "open",
    }])
    updates = []
    monkeypatch.setattr(main, "update_request",
                        lambda key, status, operation_id=None, detail=None:
                        updates.append((key, status, operation_id)))
    class FakeReadClient:
        @classmethod
        def from_profile(cls, mode):
            return cls()
        def read_operation_status(self, operation_id):
            return {"operation_id": operation_id, "client_request_id": "open-009", "status": "pending"}
        def read_snapshot(self):
            return {"orders": [], "positions": []}
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    result = main._reconcile_live_lifecycle()
    assert result["status"] == "pending"
    assert result["operations_reconciled"] == 0
    assert result["pending_operations"] == 1
    assert auto_live.get_state()["lifecycle_status"] == "pending"
    assert auto_live.get_state()["armed"] == "1"


def test_demo_lifecycle_reconciles_demo_operations_and_positions(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "demo-auto.db"))
    auto_live.select_account("demo")
    auto_live.set_state(armed="1")
    monkeypatch.setattr(main, "unresolved_requests", lambda limit=100: [{
        "idempotency_key": "demo:demo-open-001", "operation_id": "22345",
        "status": "accepted", "action": "open",
    }])
    updates = []
    monkeypatch.setattr(main, "update_request",
                        lambda key, status, operation_id=None, detail=None:
                        updates.append((key, status, operation_id)))
    class FakeReadClient:
        @classmethod
        def from_profile(cls, mode):
            assert mode == "demo"
            return cls()
        def read_operation_status(self, operation_id):
            return {"operation_id": operation_id, "client_request_id": "demo-open-001",
                    "status": "confirmed"}
        def read_snapshot(self):
            return {"orders": [{"order_type": "sltp", "state": "placed",
                                "position_id": "9901", "stop_loss_price": "1.09000",
                                "take_profit_price": "1.12000"}],
                    "positions": [{"position_id": "9901", "direction": "buy",
                                   "open_price": "1.10000", "volume": "0.01"}]}
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    result = main._reconcile_live_lifecycle("demo")
    assert result["status"] == "healthy"
    assert result["account_mode"] == "demo"
    assert result["operations_reconciled"] == 1
    assert updates == [("demo:demo-open-001", "confirmed", "22345")]
    assert auto_live.get_state()["lifecycle_status"] == "healthy"

def test_demo_history_sync_blocks_invalid_saved_gateway_without_broker_call(monkeypatch):
    monkeypatch.setenv("TSL_AI_DEMO_HISTORY_SYNC_ENABLED", "true")
    monkeypatch.setattr(main, "exness_profile_status", lambda: {
        "demo": {"configured": True, "gateway_valid": False, "gateway_requires_update": True}
    })

    class NoBrokerCall:
        @classmethod
        def from_profile(cls, mode):
            raise AssertionError("invalid Demo gateway must not contact Exness")

    monkeypatch.setattr(main, "ExnessReadOnlyClient", NoBrokerCall)
    result = main._sync_demo_learning_history()
    assert result["status"] == "blocked_gateway_update_required"
    assert result["gateway_requires_update"] is True
    assert result["pages_read"] == 0


def test_real_history_sync_blocks_invalid_saved_gateway_without_broker_call(monkeypatch):
    monkeypatch.setenv("TSL_AI_REAL_HISTORY_SYNC_ENABLED", "true")
    monkeypatch.setattr(main, "exness_profile_status", lambda: {
        "real": {"configured": True, "gateway_valid": False, "gateway_requires_update": True}
    })

    class NoBrokerCall:
        @classmethod
        def from_profile(cls, mode):
            raise AssertionError("invalid Real gateway must not contact Exness")

    monkeypatch.setattr(main, "ExnessReadOnlyClient", NoBrokerCall)
    result = main._sync_real_learning_history()
    assert result["status"] == "blocked_gateway_update_required"
    assert result["gateway_requires_update"] is True
    assert result["pages_read"] == 0
