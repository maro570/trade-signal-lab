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
    switched = threading.Event()

    def run_cycle():
        with auto_live.active_account_cycle() as mode:
            assert mode == "demo"
            entered.set()
            assert release.wait(2)

    def switch():
        assert entered.wait(2)
        auto_live.select_account("real")
        switched.set()

    cycle_thread = threading.Thread(target=run_cycle)
    switch_thread = threading.Thread(target=switch)
    cycle_thread.start()
    switch_thread.start()
    assert entered.wait(2)
    assert not switched.wait(0.05)
    release.set()
    cycle_thread.join(2)
    switch_thread.join(2)
    assert not cycle_thread.is_alive()
    assert not switch_thread.is_alive()
    assert auto_live.active_account() == "real"


def test_engine_and_strategy_configs_are_separate_by_account(monkeypatch, tmp_path):
    import engine_config_store
    import strategy_config_store

    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(tmp_path / "engines.sqlite3"))
    monkeypatch.setenv("TSL_STRATEGY_CONFIG_DB_PATH", str(tmp_path / "strategies.sqlite3"))

    with engine_config_store.account_scope("demo"), strategy_config_store.account_scope("demo"):
        demo_engine = engine_config_store.get_config()
        demo_strategy = strategy_config_store.get_config()
        changed_engine = {"global": demo_engine["global"], "engines": {
            key: dict(value) for key, value in demo_engine["engines"].items()}}
        changed_engine["engines"]["chronos_2"]["weight"] = 1.25
        engine_config_store.save_config(changed_engine, demo_engine["revision"], "demo_test")
        changed_strategy = {"global": demo_strategy["global"], "strategies": {
            key: dict(value) for key, value in demo_strategy["strategies"].items()}}
        changed_strategy["strategies"]["macd_roc_momentum"]["weight"] = 1.2
        strategy_config_store.save_config(changed_strategy, demo_strategy["revision"], "demo_test")

    with engine_config_store.account_scope("real"), strategy_config_store.account_scope("real"):
        real_engine = engine_config_store.get_config()
        real_strategy = strategy_config_store.get_config()
        assert real_engine["engines"]["chronos_2"]["weight"] == 1.0
        assert real_strategy["strategies"]["macd_roc_momentum"]["weight"] == 1.0
        assert real_engine["revision"] == 0
        assert real_strategy["revision"] == 0

    with engine_config_store.account_scope("demo"), strategy_config_store.account_scope("demo"):
        assert engine_config_store.get_config()["engines"]["chronos_2"]["weight"] == 1.25
        assert strategy_config_store.get_config()["strategies"]["macd_roc_momentum"]["weight"] == 1.2


def test_forward_forecast_evidence_is_account_attributed(monkeypatch, tmp_path):
    import forecast_monitor

    monkeypatch.setenv("TSL_FORECAST_DB_PATH", str(tmp_path / "forecasts.sqlite3"))
    for mode in ("demo", "real"):
        row = forecast_monitor.record_forecast(
            symbol="EURUSD", timeframe="5m", model="chronos_2",
            horizon_candles=1, origin_close=1.1, forecast_close=1.101,
            target_timestamp=1000, source_key=f"{mode}-unique-forecast",
            account_mode=mode)
        forecast_monitor.resolve_forecast(row["id"], 1.102)
    demo = forecast_monitor.performance_report(account_mode="demo", limit=20)
    real = forecast_monitor.performance_report(account_mode="real", limit=20)
    assert demo["metrics"]["samples"] == 1
    assert real["metrics"]["samples"] == 1
    assert demo["records"][0]["account_mode"] == "demo"
    assert real["records"][0]["account_mode"] == "real"
