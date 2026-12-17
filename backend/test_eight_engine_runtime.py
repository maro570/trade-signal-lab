import json
from types import SimpleNamespace

import pytest

import eight_engine_runtime as runtime


def candles(count=512):
    return [
        {"timestamp": 1_700_000_000 + index * 60, "open": 1.1, "high": 1.101,
         "low": 1.099, "close": 1.1 + index * 0.000001, "volume": 10.0}
        for index in range(count)
    ]


def test_validates_full_chronological_ohlc_context():
    rows = runtime._validated_candles(candles())
    assert len(rows) == 512
    with pytest.raises(ValueError, match="512"):
        runtime._validated_candles(candles(511))
    broken = candles()
    broken[-1]["timestamp"] = broken[-2]["timestamp"]
    with pytest.raises(ValueError, match="strictly"):
        runtime._validated_candles(broken)


def test_single_engine_uses_its_own_process_and_local_checkpoint(tmp_path, monkeypatch):
    engine_root = tmp_path / "envs"
    model_root = tmp_path / "models"
    python = engine_root / "chronos" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("python")
    checkpoint = model_root / "chronos-bolt-tiny"
    checkpoint.mkdir(parents=True)
    worker = tmp_path / "eight_engine_worker.py"
    worker.write_text("# worker")
    monkeypatch.setattr(runtime, "ENV_ROOT", engine_root)
    monkeypatch.setattr(runtime, "MODEL_ROOT", model_root)
    monkeypatch.setattr(runtime, "WORKER", worker)
    monkeypatch.setattr(runtime, "memory_headroom_mb", lambda: 4096)
    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["env"] = kwargs["env"]
        return SimpleNamespace(returncode=0, stdout='TSL_ENGINE_RESULT=' + json.dumps({
            "engine_id": "chronos_bolt_tiny", "forecast_close": [1.1011, 1.1022, 1.1033],
            "last_close": 1.1, "return_pct": 0.0, "execution": "research_only"
        }))

    monkeypatch.setattr(runtime.subprocess, "run", fake_run)
    result = runtime.run_engine_forecast("chronos_bolt_tiny", candles(), "1m")
    assert result["engine_id"] == "chronos_bolt_tiny"
    assert result["return_pct"] > 0
    assert result["memory_budget"]["headroom_before_mb"] == 4096
    assert result["memory_budget"]["required_headroom_mb"] == 1011
    assert captured["command"][0] == str(python)
    assert captured["env"]["HF_HUB_OFFLINE"] == "1"
    assert captured["env"]["TSL_ENGINE_CHECKPOINT"] == str(checkpoint)
    assert captured["env"]["TSL_FOUNDATION_DEVICE"] == "cpu"


def test_ensemble_runs_every_capacity_engine_sequentially_and_never_marks_live_eligible(monkeypatch):
    calls = []

    def fake_engine(engine_id, rows, timeframe, prediction_length):
        calls.append(engine_id)
        return {"engine_id": engine_id, "return_pct": 0.2 if len(calls) < 7 else -0.1,
                "forecast_close": [1.2] * prediction_length}

    monkeypatch.setattr(runtime, "run_engine_forecast", fake_engine)
    result = runtime.run_eight_engine_ensemble(candles(), "5m")
    assert tuple(calls) == runtime.ensemble_execution_order()
    assert result["engines_succeeded"] == len(runtime.CAPACITY_ENGINE_IDS)
    assert result["complete"] is True
    assert result["live_eligible"] is False
    assert result["execution"] == "research_only_no_orders_sent"
    assert result["research_direction"] == "BUY"


def test_incomplete_ensemble_is_wait_only(monkeypatch):
    def fake_engine(engine_id, rows, timeframe, prediction_length):
        if engine_id == "toto_2_4m":
            raise RuntimeError("test failure")
        return {"engine_id": engine_id, "return_pct": 0.3, "forecast_close": [1.2] * prediction_length}

    monkeypatch.setattr(runtime, "run_engine_forecast", fake_engine)
    result = runtime.run_eight_engine_ensemble(candles(), "15m")
    assert result["complete"] is False
    assert result["research_direction"] == "WAIT"
    assert result["live_eligible"] is False
    assert result["engines_succeeded"] == len(runtime.CAPACITY_ENGINE_IDS) - 1
    assert result["failures"][0]["engine_id"] == "toto_2_4m"


def test_unknown_engine_is_rejected():
    with pytest.raises(ValueError, match="unknown_engine"):
        runtime.run_engine_forecast("not-an-engine", candles(), "1m")


def test_concurrent_ensemble_is_rejected_to_protect_memory():
    assert runtime._ENSEMBLE_LOCK.acquire(blocking=False)
    try:
        with pytest.raises(RuntimeError, match="already_running"):
            runtime.run_eight_engine_ensemble(candles(), "1m")
    finally:
        runtime._ENSEMBLE_LOCK.release()

def test_eight_engine_ensemble_blocks_low_memory_before_loading_models(monkeypatch):
    monkeypatch.setattr(runtime, "memory_headroom_mb", lambda: 139)
    monkeypatch.setattr(
        runtime, "_run_eight_engine_ensemble_locked",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("model batch must not start")),
    )
    with pytest.raises(RuntimeError, match="low_memory_headroom:139MB"):
        runtime.run_eight_engine_ensemble(candles(), "1m")


def test_eight_engine_ensemble_fails_closed_when_memory_is_unknown(monkeypatch):
    monkeypatch.setattr(runtime, "memory_headroom_mb", lambda: None)
    with pytest.raises(RuntimeError, match="memory_headroom_unavailable"):
        runtime.run_eight_engine_ensemble(candles(), "1m")



def test_engine_controls_apply_weights_without_disabling_any_engine(tmp_path, monkeypatch):
    import engine_config_store
    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(tmp_path / "engines.sqlite3"))
    config = engine_config_store.get_config()
    payload = {"global": config["global"], "engines": config["engines"]}
    payload["engines"]["chronos_bolt_tiny"]["weight"] = 3.0
    engine_config_store.save_config(payload, 0)
    calls = []
    def fake_engine(engine_id, rows, timeframe, prediction_length):
        calls.append(engine_id)
        return {"engine_id": engine_id, "return_pct": 0.2 if engine_id == "chronos_bolt_tiny" else -0.1,
                "forecast_close": [1.2] * prediction_length}
    monkeypatch.setattr(runtime, "run_engine_forecast", fake_engine)
    monkeypatch.setattr(runtime, "memory_headroom_mb", lambda: 2048)
    result = runtime.run_eight_engine_ensemble(candles(), "5m")
    assert tuple(calls) == runtime.ensemble_execution_order()
    assert len(calls) == len(runtime.ensemble_execution_order())
    assert result["complete"] is True
    assert result["engines_expected"] == len(runtime.CAPACITY_ENGINE_IDS)
    weights = {row["engine_id"]: row["decision_weight"] for row in result["engines"]}
    assert weights["chronos_bolt_tiny"] == 3.0
    assert result["live_eligible"] is False


def test_engine_controls_reject_disabling_an_engine_or_lowering_minimum(tmp_path, monkeypatch):
    import engine_config_store
    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(tmp_path / "engines.sqlite3"))
    config = engine_config_store.get_config()
    payload = {"global": config["global"], "engines": config["engines"]}
    payload["global"]["minimum_active_engines"] = 5
    for key in list(payload["engines"])[4:]:
        payload["engines"][key]["enabled"] = False
    with pytest.raises(ValueError):
        engine_config_store.save_config(payload, 0)

    # Even a legacy persisted configuration cannot weaken the runtime's gate: a config
    # that leaves one capacity engine out is refused, whatever minimum it asks for.
    legacy_engines = {key: dict(value) for key, value in payload["engines"].items()}
    legacy_engines[runtime.CAPACITY_ENGINE_IDS[0]]["enabled"] = False
    legacy = {"global": {"minimum_active_engines": len(runtime.CAPACITY_ENGINE_IDS) - 1,
                         "maximum_dispersion_pct": 2.0},
              "engines": legacy_engines}
    monkeypatch.setattr(engine_config_store, "get_config", lambda: legacy)
    monkeypatch.setattr(runtime, "memory_headroom_mb", lambda: 2048)
    monkeypatch.setattr(runtime, "run_engine_forecast", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not run")))
    result = runtime._run_eight_engine_ensemble_locked(candles(), "5m")
    assert result["research_direction"] == "WAIT"
    assert result["complete"] is False
    assert result["live_eligible"] is False
    assert "minimum_active_engine_count_not_met" in result["live_blockers"]


def test_engine_below_its_measured_peak_is_allowed_and_only_the_floor_refuses(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setenv("TSL_ENGINE_MEMORY_RECORD_PATH", str(tmp_path / "memory.jsonl"))
    # 1400 MB is above the floor but below chronos_2's measured peak plus reserve.
    # The run may over-commit reclaimable page cache; missing local paths are the
    # next check, so the resource gate is passed rather than refused.
    monkeypatch.setattr(runtime, "memory_headroom_mb", lambda: 1400)
    monkeypatch.setattr(runtime.subprocess, "run", lambda *a, **k: calls.append(a))
    with pytest.raises(RuntimeError, match="dedicated_model_python_missing"):
        runtime.run_engine_forecast("chronos_2", candles(), "1m")
    assert calls == []

    # Under the floor the engine never starts, and the refusal is recorded.
    monkeypatch.setenv("TSL_ENGINE_MIN_FREE_FLOOR_MB", "64")
    monkeypatch.setattr(runtime, "memory_headroom_mb", lambda: 63)
    with pytest.raises(RuntimeError, match="chronos_2: memory_floor_blocked:63MB_available:64MB_floor"):
        runtime.run_engine_forecast("chronos_2", candles(), "1m")
    assert calls == []
    events = [json.loads(line) for line in (tmp_path / "memory.jsonl").read_text().splitlines()]
    assert events[-1]["event"] == "blocked_at_floor"
    assert events[-1]["available_mb"] == 63

def test_engine_batch_pauses_and_resumes_local_ai_server(monkeypatch, tmp_path):
    stopped = {"value": False}
    calls = []
    monkeypatch.setattr(runtime.local_ai_runtime, "_LOCAL_AI_ROOT", tmp_path)
    (tmp_path / "stop-local-ai.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    monkeypatch.setattr(runtime, "_local_ai_server_pid", lambda: None if stopped["value"] else 4321)
    monkeypatch.setattr(runtime, "_pid_is_llama_server", lambda pid: not stopped["value"])
    def stop_process(command, **kwargs):
        calls.append(command[-1])
        stopped["value"] = True
        return SimpleNamespace(returncode=0, stdout="stopped")
    monkeypatch.setattr(runtime.subprocess, "run", stop_process)
    monkeypatch.setattr(runtime.local_ai_runtime, "_enabled", lambda: True)
    monkeypatch.setattr(runtime.local_ai_runtime, "_try_start_local_server",
                        lambda: {"started": True, "reason": "start_command_accepted"})
    monkeypatch.setattr(runtime, "memory_headroom_mb", lambda: 2048)
    monkeypatch.setattr(runtime, "_run_eight_engine_ensemble_locked",
                        lambda *args, **kwargs: {"complete": True, "engines_succeeded": 7})
    result = runtime.run_eight_engine_ensemble(candles(), "5m")
    assert calls == ["stop-local-ai.sh"]
    assert result["local_ai_coordination"]["paused_for_engine_batch"] is True
    assert result["local_ai_coordination"]["resume"]["status"] == "started"
    assert runtime.local_ai_runtime._LOCAL_AI_EXECUTION_LOCK.locked() is False


def test_engine_batch_defers_while_local_ai_chat_owns_execution_lock(monkeypatch):
    lock = runtime.local_ai_runtime._LOCAL_AI_EXECUTION_LOCK
    assert lock.acquire(blocking=False)
    try:
        monkeypatch.setattr(runtime, "_run_eight_engine_ensemble_locked",
                            lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must defer")))
        with pytest.raises(RuntimeError, match="local_ai_busy_engine_batch_deferred"):
            runtime.run_eight_engine_ensemble(candles(), "1m")
    finally:
        lock.release()


def test_engine_batch_does_not_restart_local_ai_when_it_was_not_running(monkeypatch):
    monkeypatch.setattr(runtime, "_local_ai_server_pid", lambda: None)
    monkeypatch.setattr(runtime.local_ai_runtime, "_try_start_local_server",
                        lambda: (_ for _ in ()).throw(AssertionError("must not start")))
    monkeypatch.setattr(runtime, "memory_headroom_mb", lambda: 2048)
    monkeypatch.setattr(runtime, "_run_eight_engine_ensemble_locked",
                        lambda *args, **kwargs: {"complete": True})
    result = runtime.run_eight_engine_ensemble(candles(), "1m")
    assert result["local_ai_coordination"]["paused_for_engine_batch"] is False
    assert result["local_ai_coordination"]["resume"]["status"] == "not_running_before_engine_batch"



def test_memory_refusals_are_counted_without_stopping_the_batch(monkeypatch):
    attempted = []

    refused_ids = set(runtime.CAPACITY_ENGINE_IDS[-2:])

    def fake_engine(engine_id, rows, timeframe, prediction_length):
        attempted.append(engine_id)
        if engine_id in refused_ids:
            raise RuntimeError(
                engine_id + ": memory_budget_blocked:1205MB_available:1452MB_required_including_reserve")
        return {"engine_id": engine_id, "return_pct": 0.2, "forecast_close": [1.2] * prediction_length}

    monkeypatch.setattr(runtime, "run_engine_forecast", fake_engine)
    result = runtime.run_eight_engine_ensemble(candles(), "5m")

    # Every engine is attempted, so the refusals are countable instead of hidden
    # behind the first one that does not fit.
    assert tuple(attempted) == runtime.ensemble_execution_order()
    assert result["engines_attempted"] == len(runtime.CAPACITY_ENGINE_IDS)
    assert result["engines_succeeded"] == len(runtime.CAPACITY_ENGINE_IDS) - 2
    assert result["engines_refused"] == 2
    assert {item["engine_id"] for item in result["refused_engines"]} == refused_ids
    assert all(item["refused_by"] == "engine_memory_gate" for item in result["failures"])
    assert result["complete"] is False
    assert result["research_direction"] == "WAIT"
    assert result["live_eligible"] is False
