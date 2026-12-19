from __future__ import annotations


def test_demo_and_real_auto_live_state_are_independent_and_resumable(monkeypatch, tmp_path):
    import auto_live

    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto-live.sqlite3"))

    auto_live.select_account("demo")
    auto_live.set_state(armed="1", instrument="EURUSD", scan_cursor=17,
                        scan_candle_cursors='{"EURUSD|5m":123}', orders_sent=4)

    auto_live.select_account("real")
    assert auto_live.get_state()["account_mode"] == "real"
    assert auto_live.get_state()["armed"] == "0"
    auto_live.set_state(armed="1", instrument="XAUUSD", scan_cursor=3,
                        scan_candle_cursors='{"XAUUSD|15m":456}', orders_sent=1)

    auto_live.select_account("demo")
    demo = auto_live.get_state()
    assert demo["armed"] == "1"
    assert demo["instrument"] == "EURUSD"
    assert demo["scan_cursor"] == "17"
    assert demo["scan_candle_cursors"] == '{"EURUSD|5m":123}'
    assert demo["orders_sent"] == "4"

    auto_live.select_account("real")
    real = auto_live.get_state()
    assert real["armed"] == "1"
    assert real["instrument"] == "XAUUSD"
    assert real["scan_cursor"] == "3"
    assert real["scan_candle_cursors"] == '{"XAUUSD|15m":456}'
    assert real["orders_sent"] == "1"


def test_account_scope_routes_background_state_writes_to_correct_account(monkeypatch, tmp_path):
    import auto_live

    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto-live.sqlite3"))
    auto_live.select_account("demo")
    with auto_live.account_scope("real"):
        auto_live.set_state(last_decision="REAL_ONLY")
    assert auto_live.get_state("real")["last_decision"] == "REAL_ONLY"
    assert auto_live.get_state("demo")["last_decision"] == ""



def test_account_scoped_arming_does_not_change_global_active_account(monkeypatch, tmp_path):
    import auto_live

    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "scoped-arming.sqlite3"))
    auto_live.select_account("demo")
    with auto_live.account_scope("real"):
        auto_live.set_state(armed="1", last_decision="REAL_PREPARED")

    assert auto_live.active_account() == "demo"
    assert auto_live.get_state("demo")["armed"] == "0"
    assert auto_live.get_state("real")["armed"] == "1"

def test_legacy_single_account_state_migrates_without_loss(monkeypatch, tmp_path):
    import sqlite3
    import auto_live

    path = tmp_path / "legacy.sqlite3"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE auto_live_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    con.executemany("INSERT INTO auto_live_state(key,value) VALUES(?,?)", [
        ("account_mode", "real"), ("armed", "0"), ("instrument", "GBPUSD"),
        ("scan_cursor", "29"), ("last_decision", "WAIT"),
    ])
    con.commit()
    con.close()
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(path))

    real = auto_live.get_state("real")
    assert real["instrument"] == "GBPUSD"
    assert real["scan_cursor"] == "29"
    assert real["last_decision"] == "WAIT"
    assert auto_live.get_state("demo")["instrument"] == "EURUSD"


def test_account_switch_waits_for_inflight_cycle(monkeypatch, tmp_path):
    import threading
    import auto_live

    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "cycle-lock.sqlite3"))
    auto_live.select_account("demo")
    entered = threading.Event()
    release = threading.Event()
    blocked_on_lock = threading.Event()
    switched = threading.Event()

    class ObservedLock:
        def __init__(self):
            self.lock = threading.RLock()
        def __enter__(self):
            if threading.current_thread().name == "switch-thread":
                if not self.lock.acquire(blocking=False):
                    blocked_on_lock.set()
                    self.lock.acquire()
            else:
                self.lock.acquire()
            return self
        def __exit__(self, exc_type, exc, tb):
            self.lock.release()

    monkeypatch.setattr(auto_live, "_ACTIVE_ACCOUNT_LOCK", ObservedLock())

    def run_cycle():
        with auto_live.active_account_cycle() as mode:
            assert mode == "demo"
            entered.set()
            assert release.wait(2)

    def switch():
        assert entered.wait(2)
        auto_live.select_account("real")
        switched.set()

    cycle_thread = threading.Thread(target=run_cycle, name="cycle-thread")
    switch_thread = threading.Thread(target=switch, name="switch-thread")
    cycle_thread.start()
    switch_thread.start()
    assert entered.wait(2)
    assert blocked_on_lock.wait(2)
    assert not switched.is_set()
    release.set()
    cycle_thread.join(2)
    switch_thread.join(2)
    assert not cycle_thread.is_alive()
    assert not switch_thread.is_alive()
    assert auto_live.active_account() == "real"
def test_forward_forecast_evidence_is_account_attributed(monkeypatch, tmp_path):
    import forecast_monitor

    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "forecasts.sqlite3"))
    for mode in ("demo", "real"):
        row = forecast_monitor.record_forecast(
            symbol="EURUSD", timeframe="5m", model="kronos_mini",
            horizon_candles=1, origin_close=1.1, forecast_close=1.101,
            target_timestamp=1000, source_key=f"{mode}-unique-forecast",
            account_mode=mode, ensemble_complete=True)
        forecast_monitor.resolve_forecast(row["id"], 1.102)
    demo = forecast_monitor.performance_report(account_mode="demo", limit=20)
    real = forecast_monitor.performance_report(account_mode="real", limit=20)
    assert demo["metrics"]["samples"] == 1
    assert real["metrics"]["samples"] == 1
    assert demo["records"][0]["account_mode"] == "demo"
    assert real["records"][0]["account_mode"] == "real"
def test_rearming_resumes_saved_scan_and_risk_progress(monkeypatch, tmp_path):
    import auto_live
    import main

    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "resume.sqlite3"))
    auto_live.set_state(account_mode="demo", instrument="EURUSD", timeframe="5m",
        scan_all="1", scan_cursor="18", scan_total="120", scan_processed="90",
        scan_candle_cursors='{"EURUSD|5m":12345}', scan_recent_candidates='["candidate-a"]',
        day="2026-12-12", day_equity="1000", orders_sent="2",
        pending_candidate="pending-a", pending_expires_at="9999999999",
        pending_candidate_id="candidate-a", last_candle_ts="12345")
    resumed = main._auto_live_resume_fields("demo", "EURUSD", "5m", True, scan_total=125)
    assert resumed["scan_cursor"] == "18"
    assert resumed["scan_processed"] == "90"
    assert resumed["scan_total"] == 125
    assert resumed["scan_candle_cursors"] == '{"EURUSD|5m":12345}'
    assert resumed["scan_recent_candidates"] == '["candidate-a"]'
    assert resumed["day"] == "2026-12-12"
    assert resumed["day_equity"] == "1000"
    assert resumed["orders_sent"] == "2"
    # Stale approvals are deliberately discarded on re-arm; durable scan and risk progress remain.
    assert resumed["pending_candidate"] == ""
    assert resumed["pending_candidate_id"] == ""
    assert resumed["pending_expires_at"] == "0"
    changed_scope = main._auto_live_resume_fields("demo", "XAUUSD", "15m", True, scan_total=60)
    assert changed_scope["scan_cursor"] == "0"
    assert changed_scope["scan_candle_cursors"] == "{}"
    assert changed_scope["last_candle_ts"] == "0"
    assert changed_scope["day"] == "2026-12-12"
    assert changed_scope["orders_sent"] == "2"
def test_api_account_switch_disarms_both_sessions_and_preserves_saved_progress(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    import auto_live
    import main

    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "switch-safety.sqlite3"))
    monkeypatch.setattr(main, "exness_profile_status", lambda: {
        "demo": {"configured": True}, "real": {"configured": True},
    })

    auto_live.select_account("demo")
    auto_live.set_state(
        armed="1", instrument="EURUSD", scan_cursor="17",
        scan_candle_cursors='{"EURUSD|5m":123}',
        pending_candidate='{"candidate_id":"demo-stale"}',
        pending_candidate_id="demo-stale", pending_expires_at="9999999999",
    )
    with auto_live.account_scope("real"):
        auto_live.set_state(
            armed="1", instrument="XAUUSD", scan_cursor="9",
            scan_candle_cursors='{"XAUUSD|15m":456}',
            pending_candidate='{"candidate_id":"real-stale"}',
            pending_candidate_id="real-stale", pending_expires_at="9999999999",
        )

    response = TestClient(main.app).post(
        "/exness/live/auto/select", json={"account_mode": "real"}
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["account_mode"] == "real"
    assert payload["armed"] is False
    assert "manually re-arm" in payload["switch_notice"].lower()

    demo = auto_live.get_state("demo")
    real = auto_live.get_state("real")
    assert demo["armed"] == "0"
    assert real["armed"] == "0"
    assert demo["instrument"] == "EURUSD"
    assert demo["scan_cursor"] == "17"
    assert demo["scan_candle_cursors"] == '{"EURUSD|5m":123}'
    assert real["instrument"] == "XAUUSD"
    assert real["scan_cursor"] == "9"
    assert real["scan_candle_cursors"] == '{"XAUUSD|15m":456}'
    for state in (demo, real):
        assert state["pending_candidate"] == ""
        assert state["pending_candidate_id"] == ""
        assert state["pending_expires_at"] == "0"



def test_selecting_already_active_account_does_not_claim_it_was_disarmed(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    import auto_live
    import main

    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "same-account-select.sqlite3"))
    monkeypatch.setattr(main, "exness_profile_status", lambda: {
        "demo": {"configured": True}, "real": {"configured": True},
    })
    auto_live.select_account("demo")
    auto_live.set_state(armed="1", last_decision="WAIT")

    response = TestClient(main.app).post(
        "/exness/live/auto/select", json={"account_mode": "demo"}
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["account_mode"] == "demo"
    assert payload["account_switched"] is False
    assert payload["armed"] is True
    assert "already selected" in payload["switch_notice"]
    assert "disarmed" not in payload["switch_notice"]



def test_approval_rejects_candidate_from_a_different_account(monkeypatch, tmp_path):
    import json
    import time
    from fastapi.testclient import TestClient
    import auto_live
    import main

    token = "test-approval-token-that-is-long-enough"
    monkeypatch.setenv("APP_CONFIG_TOKEN", token)
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "cross-account-approval.sqlite3"))
    auto_live.select_account("demo")
    candidate = {
        "candidate_id": "candidate-123456",
        "account_mode": "real",
        "expires_at": int(time.time()) + 600,
    }
    auto_live.select_account("demo")
    auto_live.set_state(
        armed="1",
        pending_candidate=json.dumps(candidate),
        pending_candidate_id=candidate["candidate_id"],
        pending_expires_at=str(candidate["expires_at"]),
    )

    response = TestClient(main.app).post(
        "/exness/live/auto/approve",
        json={"candidate_id": candidate["candidate_id"], "account_mode": "real", "confirm": True},
        headers={"X-Live-Trade-Confirm": token},
    )

    assert response.status_code == 409
    assert "does not match the selected account" in response.json()["detail"]
    assert auto_live.active_account() == "demo"
    assert auto_live.get_state("demo")["pending_candidate_id"] == candidate["candidate_id"]



def test_explicit_account_mode_state_write_never_changes_global_selection(monkeypatch, tmp_path):
    import auto_live

    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "explicit-state-write.sqlite3"))
    auto_live.select_account("demo")
    auto_live.set_state(account_mode="real", armed="1", last_decision="REAL_PREPARED")

    assert auto_live.active_account() == "demo"
    assert auto_live.get_state("demo")["armed"] == "0"
    assert auto_live.get_state("real")["armed"] == "1"
    assert auto_live.get_state("real")["last_decision"] == "REAL_PREPARED"



def test_explicit_start_rearms_only_requested_account_inside_switch_lock(monkeypatch, tmp_path):
    import auto_live
    import main

    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "start-switch-lock.sqlite3"))
    auto_live.select_account("demo")
    auto_live.set_state(armed="1", instrument="EURUSD", scan_cursor="12")
    with auto_live.account_scope("real"):
        auto_live.set_state(armed="1", instrument="XAUUSD", scan_cursor="4")

    # This is the same critical section used by the start endpoints. The
    # re-entrant lock must cover disarm, selection and the requested re-arm.
    with auto_live.active_account_cycle():
        main._select_auto_live_account_for_start("real")
        auto_live.set_state(account_mode="real", armed="1")

    assert auto_live.active_account() == "real"
    assert auto_live.get_state("demo")["armed"] == "0"
    assert auto_live.get_state("real")["armed"] == "1"
    assert auto_live.get_state("demo")["instrument"] == "EURUSD"
    assert auto_live.get_state("real")["instrument"] == "XAUUSD"
def test_partial_legacy_migration_is_completed_without_overwriting_namespaced_values(monkeypatch, tmp_path):
    import sqlite3
    from contextlib import closing
    import auto_live

    path = tmp_path / "partially-migrated.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        with db:
            db.execute("CREATE TABLE auto_live_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.executemany("INSERT INTO auto_live_state(key,value) VALUES(?,?)", [
                ("account_mode", "real"),
                ("armed", "1"),
                ("instrument", "GBPUSD"),
                ("scan_cursor", "29"),
                ("real:instrument", "XAUUSD"),
            ])
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(path))

    migrated = auto_live.get_state("real")
    assert auto_live.active_account() == "real"
    assert migrated["armed"] == "1"
    assert migrated["instrument"] == "XAUUSD"
    assert migrated["scan_cursor"] == "29"

    auto_live.set_state(account_mode="real", instrument="USDJPY")
    assert auto_live.get_state("real")["instrument"] == "USDJPY"
    with closing(sqlite3.connect(path)) as db:
        marker = db.execute(
            "SELECT value FROM auto_live_state WHERE key='__legacy_migration_complete__'"
        ).fetchone()
        legacy_instrument = db.execute(
            "SELECT value FROM auto_live_state WHERE key='instrument'"
        ).fetchone()
    assert marker == ("1",)
    assert legacy_instrument == ("GBPUSD",)



def test_auto_live_status_reads_requested_profile_without_switching_active_account(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    import auto_live
    import main

    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "status-profile.sqlite3"))
    auto_live.select_account("demo")
    auto_live.set_state(armed="1", last_decision="DEMO_PROFILE")
    with auto_live.account_scope("real"):
        auto_live.set_state(armed="0", last_decision="REAL_PROFILE")

    response = TestClient(main.app).get("/exness/live/auto/status?account_mode=real")

    assert response.status_code == 200
    payload = response.json()
    assert payload["account_mode"] == "real"
    assert payload["last_decision"] == "REAL_PROFILE"
    assert auto_live.active_account() == "demo"
    assert auto_live.get_state()["last_decision"] == "DEMO_PROFILE"
