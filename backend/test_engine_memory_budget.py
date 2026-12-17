"""Measured engine memory peaks, the free-memory floor, and the over-commit record.

The peak table is measurement, not folklore: every engine reports its own peak RSS
on every run, and the approved set must match what the runtime can actually load.
"""
import json
from types import SimpleNamespace

import pytest

import decision_fusion
import eight_engine_runtime as runtime


def candles(count=512):
    rows = []
    price = 1.08
    for index in range(count):
        price *= 1.0004 if index % 3 else 0.9997
        rows.append({"timestamp": 1_700_000_000 + index * 300, "open": price,
                     "high": price * 1.0006, "low": price * 0.9994,
                     "close": price, "volume": 1000.0})
    return rows


def stub_local_paths(monkeypatch, tmp_path):
    env_root = tmp_path / "envs"
    model_root = tmp_path / "models"
    for engine_id, env_name, checkpoint in runtime.ENGINE_SPECS:
        (env_root / env_name / "bin").mkdir(parents=True, exist_ok=True)
        (env_root / env_name / "bin" / "python").write_text("", encoding="utf-8")
        (model_root / checkpoint).mkdir(parents=True, exist_ok=True)
    worker = tmp_path / "eight_engine_worker.py"
    worker.write_text("", encoding="utf-8")
    monkeypatch.setattr(runtime, "ENV_ROOT", env_root)
    monkeypatch.setattr(runtime, "MODEL_ROOT", model_root)
    monkeypatch.setattr(runtime, "WORKER", worker)


def test_approved_engine_set_matches_what_the_runtime_can_load():
    assert len(runtime.ENGINE_IDS) == 8
    assert set(runtime.ENGINE_IDS) == set(decision_fusion.APPROVED_ENGINE_IDS)
    assert set(runtime.ENGINE_PEAK_RSS_MB) == set(runtime.ENGINE_IDS)


def test_sundial_is_not_an_approved_engine():
    """It cannot forecast real candles at any headroom, so it must not be counted."""
    assert "sundial_base_128m" not in runtime.ENGINE_IDS
    assert len(runtime.ENGINE_IDS) == 8


def test_every_approved_engine_has_a_worker_code_path():
    worker = runtime.__file__.replace("eight_engine_runtime.py", "eight_engine_worker.py")
    source = open(worker, encoding="utf-8").read()
    for engine_id in runtime.ENGINE_IDS:
        assert engine_id in source, engine_id + " is approved but the worker cannot load it"


def test_measured_peaks_are_recorded_with_their_provenance():
    # Measured 2026-12-16 in the deployed container; tirex was overstated by 330 MB.
    assert runtime.ENGINE_PEAK_RSS_MB["tirex"] == 930
    assert runtime.ENGINE_PEAK_RSS_MB["chronos_2"] == 1242
    assert "sundial_base_128m" not in runtime.ENGINE_PEAK_RSS_MB
    source = open(runtime.__file__, encoding="utf-8").read()
    assert "measured 2026-12-16" in source


def test_requirement_is_measured_peak_plus_reserve(monkeypatch):
    monkeypatch.delenv("TSL_ENGINE_MEMORY_RESERVE_MB", raising=False)
    assert runtime.engine_memory_requirement_mb("tirex") == 930 + 200
    monkeypatch.setenv("TSL_ENGINE_MEMORY_RESERVE_MB", "300")
    assert runtime.engine_memory_requirement_mb("tirex") == 930 + 300


def test_only_the_floor_refuses_and_unknown_headroom_fails_closed(monkeypatch):
    monkeypatch.setenv("TSL_ENGINE_MIN_FREE_FLOOR_MB", "64")
    assert runtime.engine_memory_block_reason("chronos_2", 500) is None
    assert "memory_floor_blocked" in runtime.engine_memory_block_reason("chronos_2", 63)
    assert "memory_headroom_unavailable" in runtime.engine_memory_block_reason("tirex", None)


def test_over_commit_run_is_recorded_with_peak_and_lowest_headroom(tmp_path, monkeypatch):
    stub_local_paths(monkeypatch, tmp_path)
    monkeypatch.setenv("TSL_ENGINE_MEMORY_RECORD_PATH", str(tmp_path / "memory.jsonl"))
    monkeypatch.setattr(runtime, "memory_headroom_mb", lambda: 900)
    payload = "TSL_ENGINE_RESULT=" + json.dumps({
        "engine_id": "chronos_2", "forecast_close": [1.2, 1.3, 1.4], "peak_rss_mb": 1242})
    monkeypatch.setattr(runtime.subprocess, "run",
                        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout=payload))

    result = runtime.run_engine_forecast("chronos_2", candles(), "1m")

    assert result["measured_peak_rss_mb"] == 1242
    assert result["memory_budget"]["over_commit"] is True
    assert result["memory_budget"]["headroom_before_mb"] == 900
    record = json.loads((tmp_path / "memory.jsonl").read_text().splitlines()[-1])
    assert record["event"] == "over_commit_run"
    assert record["engine_id"] == "chronos_2"
    assert record["available_before_mb"] == 900
    assert record["peak_rss_mb"] == 1242
    assert record["min_available_mb"] is not None
    assert record["completed"] is True
    assert record["worker_died"] is False


def test_failed_worker_is_recorded_as_not_completed(tmp_path, monkeypatch):
    stub_local_paths(monkeypatch, tmp_path)
    monkeypatch.setenv("TSL_ENGINE_MEMORY_RECORD_PATH", str(tmp_path / "memory.jsonl"))
    monkeypatch.setattr(runtime, "memory_headroom_mb", lambda: 900)
    monkeypatch.setattr(runtime.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(
        returncode=1, stdout='TSL_ENGINE_RESULT={"error":"RuntimeError: killed"}'))

    with pytest.raises(RuntimeError, match="killed"):
        runtime.run_engine_forecast("chronos_2", candles(), "1m")

    record = json.loads((tmp_path / "memory.jsonl").read_text().splitlines()[-1])
    assert record["completed"] is False
    assert record["worker_died"] is True


def test_runs_inside_headroom_are_not_written_to_the_record(tmp_path, monkeypatch):
    stub_local_paths(monkeypatch, tmp_path)
    record_path = tmp_path / "memory.jsonl"
    monkeypatch.setenv("TSL_ENGINE_MEMORY_RECORD_PATH", str(record_path))
    monkeypatch.setattr(runtime, "memory_headroom_mb", lambda: 4096)
    payload = "TSL_ENGINE_RESULT=" + json.dumps({
        "engine_id": "tirex", "forecast_close": [1.2, 1.3, 1.4], "peak_rss_mb": 930})
    monkeypatch.setattr(runtime.subprocess, "run",
                        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout=payload))

    result = runtime.run_engine_forecast("tirex", candles(), "1m")

    assert result["memory_budget"]["over_commit"] is False
    assert not record_path.exists()


def test_failed_record_write_is_loud_and_counted(tmp_path, monkeypatch, caplog):
    # A directory where the file should be makes the append fail with OSError.
    blocked = tmp_path / "memory.jsonl"
    blocked.mkdir()
    monkeypatch.setenv("TSL_ENGINE_MEMORY_RECORD_PATH", str(blocked))
    before = runtime.memory_record_status()

    with caplog.at_level("ERROR"):
        runtime.record_engine_memory_event({"event": "over_commit_run", "engine_id": "tirex"})

    after = runtime.memory_record_status()
    assert after["failed"] == before["failed"] + 1
    assert after["healthy"] is False
    assert after["last_error"]
    assert after["last_failure_at"]
    assert any("engine memory record write failed" in record.message for record in caplog.records)


def test_a_run_still_completes_when_the_record_cannot_be_written(tmp_path, monkeypatch):
    stub_local_paths(monkeypatch, tmp_path)
    blocked = tmp_path / "memory.jsonl"
    blocked.mkdir()
    monkeypatch.setenv("TSL_ENGINE_MEMORY_RECORD_PATH", str(blocked))
    monkeypatch.setattr(runtime, "memory_headroom_mb", lambda: 900)
    payload = "TSL_ENGINE_RESULT=" + json.dumps({
        "engine_id": "chronos_2", "forecast_close": [1.2, 1.3, 1.4], "peak_rss_mb": 1242})
    monkeypatch.setattr(runtime.subprocess, "run",
                        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout=payload))

    result = runtime.run_engine_forecast("chronos_2", candles(), "1m")

    assert result["return_pct"] > 0
    assert runtime.memory_record_status()["failed"] >= 1


def test_successful_writes_are_counted(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_ENGINE_MEMORY_RECORD_PATH", str(tmp_path / "memory.jsonl"))
    before = runtime.memory_record_status()
    runtime.record_engine_memory_event({"event": "over_commit_run", "engine_id": "tirex"})
    after = runtime.memory_record_status()
    assert after["written"] == before["written"] + 1
    assert after["path"].endswith("memory.jsonl")
    assert (tmp_path / "memory.jsonl").exists()


def test_health_exposes_the_memory_record_status():
    from fastapi.testclient import TestClient
    import main

    body = TestClient(main.app).get("/health").json()
    assert "engine_memory_record" in body
    assert set(body["engine_memory_record"]) == {"writing", "healthy"}


def test_memory_record_says_whether_a_run_came_from_the_app_or_a_harness(tmp_path, monkeypatch):
    """A hand-run harness must never look like a deployed-app engine failure."""
    import json as _json
    path = tmp_path / "memory.jsonl"
    monkeypatch.setenv("TSL_ENGINE_MEMORY_RECORD_PATH", str(path))
    monkeypatch.delenv("TSL_ENGINE_RUN_ORIGIN", raising=False)
    runtime.record_engine_memory_event({"event": "over_commit_run", "engine_id": "chronos_2"})
    monkeypatch.setenv("TSL_ENGINE_RUN_ORIGIN", "harness")
    runtime.record_engine_memory_event({"event": "over_commit_run", "engine_id": "chronos_2"})
    lines = [_json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [line["run_origin"] for line in lines] == ["deployed_app", "harness"]
    assert all(line["engine_id"] == "chronos_2" for line in lines)


def test_batch_runs_the_largest_measured_peak_first():
    order = runtime.ensemble_execution_order()
    assert set(order) == set(runtime.CAPACITY_ENGINE_IDS)
    assert order[0] == max(runtime.CAPACITY_ENGINE_IDS,
                           key=lambda engine_id: runtime.ENGINE_PEAK_RSS_MB[engine_id])
    peaks = [runtime.ENGINE_PEAK_RSS_MB[engine_id] for engine_id in order]
    assert peaks == sorted(peaks, reverse=True)


def test_public_health_does_not_publish_the_record_path_or_error():
    from fastapi.testclient import TestClient
    import main

    body = TestClient(main.app).get("/health").json()
    record = body["engine_memory_record"]
    assert set(record) == {"writing", "healthy"}
    raw = json.dumps(body)
    assert "engine_memory_over_commit.jsonl" not in raw
    assert '"last_error":' not in raw


def test_admin_route_serves_the_record_detail_behind_the_admin_token(monkeypatch):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("APP_CONFIG_TOKEN", "a" * 40)
    client = TestClient(main.app)
    denied = client.get("/admin/engine-memory-record")
    assert denied.status_code == 403
    allowed = client.get("/admin/engine-memory-record", headers={"X-Admin-Token": "a" * 40})
    assert allowed.status_code == 200
    body = allowed.json()
    assert {"path", "written", "failed", "healthy", "last_error"} <= set(body)
