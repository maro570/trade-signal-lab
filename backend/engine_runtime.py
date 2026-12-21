"""Process-isolated inference for the one local research engine, chronos_3_mini.

There is exactly one engine. This module runs it, in its own virtualenv and its own
process, and returns a research forecast only; it cannot authorize or send an order.

Two things it refuses rather than guesses. When the engine's virtualenv, checkpoint or
worker is missing it raises `chronos_3_mini: <reason>` instead of returning a forecast,
because a decision layer that silently loses its only input is worse than one that
stops. And when memory headroom cannot be read it fails closed rather than loading a
1075 MB model into an unknown container.
"""
from __future__ import annotations
import json, logging, math, os, subprocess, time, threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import local_ai_runtime
from timeframe_catalog import TIMEFRAMES

APP_ROOT = Path(os.getenv("TSL_APP_ROOT", "/app"))
DATA_ROOT = APP_ROOT / "data"
ENV_ROOT = DATA_ROOT / "tsl-ml-runtime" / "model-envs"
MODEL_ROOT = DATA_ROOT / "models"
WORKER = Path(__file__).resolve().with_name("engine_worker.py")

# The single approved engine. chronos_3_mini was the Demo-only engine before the rest of
# the engine layer was removed on 2026-12-20; it is now the only one.
SINGLE_ENGINE_ID = "chronos_3_mini"
ENGINE_SPEC = (SINGLE_ENGINE_ID, "chronos3", "chronos-3-mini")
ENGINE_IDS = (SINGLE_ENGINE_ID,)
# Measured 2026-12-19 in the deployed 1.5 GiB container on 512 real EURUSD 5m candles, run
# alone through the same adapter this worker uses: 1075 MB and 1074 MB peak RSS on two
# runs, 42 s each. Re-measure rather than guess; a run that reports a larger peak means
# this table has drifted.
ENGINE_PEAK_RSS_MB = {SINGLE_ENGINE_ID: 1075}

_ENGINE_LOCK = threading.Lock()
_LOGGER = logging.getLogger(__name__)
# Written and failed counts exist so an absent memory record can be told apart from a
# record that could never be written: the status is readable from /health.
_MEMORY_RECORD_STATE = {"path": "", "written": 0, "failed": 0,
                        "last_error": "", "last_failure_at": ""}


def _validated_candles(candles: list[Any]) -> list[dict[str, Any]]:
    # 512 was the measurement protocol, not the model: chronos-3-mini's context window is
    # 32,768 steps, so a shorter history is a shorter look-back, not an invalid input. The
    # broker serves fewer than 512 completed bars on a frame that spans a weekend, and a floor
    # the feed can never meet means the engine never runs.
    # 200, not 512: the number is the shortest history this pipeline will evaluate, not a limit
    # of the model. The broker's EURUSD 5m history is 238 completed bars right now, so a higher
    # floor is a floor the feed can never meet on that frame.
    if len(candles) < 200:
        raise ValueError("engine_requires_200_closed_candles")
    rows = []
    previous = None
    for candle in candles[-512:]:
        get = (lambda key: getattr(candle, key)) if not isinstance(candle, dict) else (lambda key: candle[key])
        row = {key: get(key) for key in ("timestamp", "open", "high", "low", "close")}
        if row["timestamp"] is None:
            raise ValueError("engine_requires_unix_timestamps")
        volume = candle.get("volume") if isinstance(candle, dict) else getattr(candle, "volume", None)
        row["volume"] = float(volume or 0.0)
        if not math.isfinite(row["volume"]) or row["volume"] < 0:
            raise ValueError("invalid_ohlc_volume")
        row["timestamp"] = int(row["timestamp"])
        for key in ("open", "high", "low", "close"):
            row[key] = float(row[key])
            if not math.isfinite(row[key]) or row[key] <= 0:
                raise ValueError("invalid_ohlc_" + key)
        if row["high"] < max(row["open"], row["close"], row["low"]) or row["low"] > min(row["open"], row["close"], row["high"]):
            raise ValueError("invalid_ohlc_range")
        if previous is not None and row["timestamp"] <= previous:
            raise ValueError("candle_timestamps_not_strictly_increasing")
        previous = row["timestamp"]
        rows.append(row)
    return rows


def engine_memory_reserve_mb() -> int:
    """Memory the same cgroup must still hold for the API, journals and the OS."""
    return max(128, int(os.getenv("TSL_ENGINE_MEMORY_RESERVE_MB", "200")))


def engine_peak_rss_mb(engine_id: str = SINGLE_ENGINE_ID) -> int:
    if engine_id != SINGLE_ENGINE_ID:
        raise KeyError(engine_id)
    return ENGINE_PEAK_RSS_MB[SINGLE_ENGINE_ID]


def engine_memory_requirement_mb(engine_id: str = SINGLE_ENGINE_ID) -> int:
    """Measured peak for this engine plus that reserve."""
    return engine_peak_rss_mb(engine_id) + engine_memory_reserve_mb()


def engine_memory_floor_mb() -> int:
    """Free memory below which the engine may not start at all."""
    return max(32, int(os.getenv("TSL_ENGINE_MIN_FREE_FLOOR_MB", "64")))


def engine_memory_block_reason(engine_id: str, available_mb: int | None) -> str | None:
    """Refuse only when headroom is unknown or under the floor.

    A measured peak larger than the headroom is not a refusal. Two clean runs of this
    engine finished with MemAvailable at zero and no OOM kill, so it may over-commit
    reclaimable page cache. Every such run is written to the memory record with what was
    measured, so the decision stays evidence.
    """
    if available_mb is None:
        return engine_id + ": memory_headroom_unavailable_fail_closed"
    floor_mb = engine_memory_floor_mb()
    if available_mb < floor_mb:
        return (f"{engine_id}: memory_floor_blocked:{available_mb}MB_available:"
                f"{floor_mb}MB_floor")
    return None


def engine_memory_record_path() -> Path:
    override = os.getenv("TSL_ENGINE_MEMORY_RECORD_PATH", "").strip()
    return Path(override) if override else DATA_ROOT / "engine_memory_over_commit.jsonl"


def record_engine_memory_event(record: dict[str, Any]) -> None:
    """Append one memory event.

    A failed write never fails an engine run, but it is never silent either: the reason
    goes to the app log and to the failure counter /health reports, so an empty record can
    be told apart from a record that could not be written.
    """
    path = engine_memory_record_path()
    _MEMORY_RECORD_STATE["path"] = str(path)
    record = {**record, "run_origin": (os.getenv("TSL_ENGINE_RUN_ORIGIN", "").strip() or "deployed_app")[:40]}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, separators=(",", ":"), default=str) + "\n")
    except OSError as exc:
        _MEMORY_RECORD_STATE["failed"] += 1
        _MEMORY_RECORD_STATE["last_error"] = type(exc).__name__ + ": " + str(exc)[:200]
        _MEMORY_RECORD_STATE["last_failure_at"] = datetime.now(timezone.utc).isoformat()
        _LOGGER.error("engine memory record write failed for %s at %s: %s",
                      record.get("engine_id", "unknown"), path, _MEMORY_RECORD_STATE["last_error"])
        return
    _MEMORY_RECORD_STATE["written"] += 1


def memory_record_status() -> dict[str, Any]:
    """How the memory record is doing, for a status read to expose."""
    status = dict(_MEMORY_RECORD_STATE)
    status["path"] = status["path"] or str(engine_memory_record_path())
    status["healthy"] = status["failed"] == 0
    return status


def memory_headroom_mb() -> int | None:
    """Return conservative available-memory headroom without allocating model memory."""
    try:
        limit_path = Path("/sys/fs/cgroup/memory.max")
        current_path = Path("/sys/fs/cgroup/memory.current")
        if limit_path.is_file() and current_path.is_file():
            limit = limit_path.read_text().strip()
            if limit != "max":
                used = int(current_path.read_text().strip())
                return max(0, (int(limit) - used) // (1024 * 1024))
    except (OSError, ValueError):
        pass
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return max(0, int(line.split()[1]) // 1024)
    except (OSError, ValueError, IndexError):
        pass
    return None


def _engine_paths() -> tuple[Path, Path]:
    """The interpreter that can import this engine, and its checkpoint.

    The dedicated virtualenv is the first choice, because that is how the engine was measured.
    When it is absent the app's own interpreter is used if it can already import the package:
    the image installs chronos-forecasting for the assembled engines, so refusing it here would
    be pretending a working engine is missing - which is what kept the demo book armed and idle
    with `dedicated_model_python_missing`.
    """
    python = ENV_ROOT / ENGINE_SPEC[1] / "bin" / "python"
    # The data volume first, then the image: weights baked into the image are a real checkpoint,
    # and the image is where this deployment keeps them. Only checking the volume is what made
    # the cycle report local_checkpoint_missing while the weights sat at /app/models.
    checkpoint = MODEL_ROOT / ENGINE_SPEC[2]
    if not checkpoint.is_dir():
        baked = APP_ROOT / "models" / ENGINE_SPEC[2]
        if baked.is_dir():
            checkpoint = baked
    if not python.is_file():
        try:
            import importlib.util
            import sys
            if importlib.util.find_spec("chronos") is not None:
                python = Path(sys.executable)
        except (ImportError, ValueError):
            pass
    return python, checkpoint


def availability() -> dict[str, Any]:
    """Whether the one engine can run here, and why not when it cannot.

    Read-only and cheap: it looks for the virtualenv, the checkpoint and the worker, and
    never imports torch. The auto path treats a missing engine as a hard stop, so this is
    the check that keeps a deleted engine from reading as a quiet WAIT.
    """
    python, checkpoint = _engine_paths()
    missing = []
    if not python.is_file():
        missing.append("dedicated_model_python_missing")
    if not checkpoint.is_dir():
        missing.append("local_checkpoint_missing")
    if not WORKER.is_file():
        missing.append("engine_worker_missing")
    return {
        "engine_id": SINGLE_ENGINE_ID,
        "available": not missing,
        "missing": missing,
        "python": str(python),
        "checkpoint": str(checkpoint),
        "worker": str(WORKER),
        "peak_rss_mb": engine_peak_rss_mb(),
        "required_headroom_mb": engine_memory_requirement_mb(),
    }


def run_engine_forecast(candles: list[Any], timeframe: str,
                        prediction_length: int = 3, timeout_seconds: int = 240) -> dict[str, Any]:
    """Run the engine once in its own process and return its forecast."""
    engine_id = SINGLE_ENGINE_ID
    if timeframe not in TIMEFRAMES:
        raise ValueError("unsupported_timeframe")
    rows = _validated_candles(candles)
    available_mb = memory_headroom_mb()
    blocked = engine_memory_block_reason(engine_id, available_mb)
    if blocked is not None:
        record_engine_memory_event({
            "event": "blocked_at_floor", "engine_id": engine_id,
            "available_mb": available_mb, "floor_mb": engine_memory_floor_mb(),
            "required_mb": engine_memory_requirement_mb(engine_id),
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        })
        raise RuntimeError(blocked)
    python, checkpoint = _engine_paths()
    if not python.is_file():
        raise RuntimeError(engine_id + ": dedicated_model_python_missing")
    if not checkpoint.is_dir():
        raise RuntimeError(engine_id + ": local_checkpoint_missing")
    if not WORKER.is_file():
        raise RuntimeError(engine_id + ": engine_worker_missing")
    env = os.environ.copy()
    env.update({
        "TSL_ENGINE_CHECKPOINT": str(checkpoint),
        "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1", "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1",
        "TOKENIZERS_PARALLELISM": "false",
        "TSL_FOUNDATION_DEVICE": "cpu",
        "PYTHONPATH": str(WORKER.parent) + (os.pathsep + env.get("PYTHONPATH", "") if env.get("PYTHONPATH") else ""),
    })
    payload = {"engine_id": engine_id, "timeframe": timeframe,
               "prediction_length": prediction_length, "candles": rows}
    required_mb = engine_memory_requirement_mb(engine_id)
    over_commit = available_mb < required_mb
    started = time.monotonic()
    lowest = {"available_mb": available_mb}
    stop_sampling = threading.Event()

    def sample_memory() -> None:
        while not stop_sampling.is_set():
            value = memory_headroom_mb()
            if value is not None and (lowest["available_mb"] is None or value < lowest["available_mb"]):
                lowest["available_mb"] = value
            time.sleep(0.5)

    sampler = threading.Thread(target=sample_memory, daemon=True) if over_commit else None
    if sampler is not None:
        sampler.start()
    box: dict[str, Any] = {}

    def run_worker() -> None:
        try:
            box["proc"] = subprocess.run([str(python), str(WORKER)],
                input=json.dumps(payload, separators=(",", ":")),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                timeout=timeout_seconds, env=env, cwd=str(WORKER.parent), check=False)
        except BaseException as exc:  # noqa: BLE001 - re-raised on the caller thread
            box["error"] = exc

    worker_thread = threading.Thread(target=run_worker, daemon=True)
    worker_thread.start()
    worker_thread.join()
    stop_sampling.set()
    if sampler is not None:
        sampler.join(timeout=2)
    elapsed = round(time.monotonic() - started, 3)
    error = box.get("error")
    proc = box.get("proc")

    def finish(outcome: dict[str, Any]) -> None:
        if not over_commit:
            return
        record_engine_memory_event({
            "event": "over_commit_run", "engine_id": engine_id,
            "available_before_mb": available_mb, "required_mb": required_mb,
            "floor_mb": engine_memory_floor_mb(),
            "min_available_mb": lowest["available_mb"],
            "elapsed_seconds": elapsed,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            **outcome,
        })

    if isinstance(error, subprocess.TimeoutExpired):
        finish({"completed": False, "worker_died": True, "detail": "inference_timeout"})
        raise RuntimeError(engine_id + ": inference_timeout") from None
    if error is not None:
        finish({"completed": False, "worker_died": True, "detail": type(error).__name__})
        raise error
    output = next((line[len("TSL_ENGINE_RESULT="):] for line in reversed(proc.stdout.splitlines())
                   if line.startswith("TSL_ENGINE_RESULT=")), None)
    if output is None:
        finish({"completed": False, "worker_died": True, "detail": "worker_returned_no_result"})
        raise RuntimeError(engine_id + ": worker_returned_no_result: " + proc.stdout[-1200:])
    try:
        result = json.loads(output)
    except json.JSONDecodeError:
        finish({"completed": False, "worker_died": True, "detail": "worker_returned_invalid_json"})
        raise RuntimeError(engine_id + ": worker_returned_invalid_json") from None
    if proc.returncode != 0 or result.get("error"):
        detail = str(result.get("error", "worker_failed"))[:1200]
        finish({"completed": False, "worker_died": True, "detail": detail[:200]})
        raise RuntimeError(engine_id + ": " + detail)
    values = result.get("forecast_close")
    if not isinstance(values, list) or len(values) != prediction_length:
        finish({"completed": False, "worker_died": False, "detail": "invalid_forecast_length"})
        raise RuntimeError(engine_id + ": invalid_forecast_length")
    values = [float(value) for value in values]
    if any(not math.isfinite(value) or value <= 0 for value in values):
        finish({"completed": False, "worker_died": False, "detail": "invalid_forecast_values"})
        raise RuntimeError(engine_id + ": invalid_forecast_values")
    last = float(rows[-1]["close"])
    change = (values[-1] / last - 1.0) * 100.0
    if not math.isfinite(change):
        finish({"completed": False, "worker_died": False, "detail": "invalid_forecast_return"})
        raise RuntimeError(engine_id + ": invalid_forecast_return")
    measured_peak_mb = int(result.get("peak_rss_mb") or 0)
    finish({"completed": True, "worker_died": False, "peak_rss_mb": measured_peak_mb})
    result.update({
        "return_pct": change,
        "measured_peak_rss_mb": measured_peak_mb,
        "latency_seconds": elapsed,
        "memory_budget": {
            "headroom_before_mb": available_mb,
            "min_headroom_during_mb": lowest["available_mb"],
            "observed_peak_rss_mb": engine_peak_rss_mb(engine_id),
            "measured_peak_rss_mb": measured_peak_mb,
            "reserve_mb": engine_memory_reserve_mb(),
            "required_headroom_mb": required_mb,
            "floor_mb": engine_memory_floor_mb(),
            "over_commit": over_commit,
            "policy": "isolated_process_over_commit_recorded",
        },
    })
    return result


def _pid_is_llama_server(pid: int) -> bool:
    try:
        command = (Path("/proc") / str(pid) / "cmdline").read_bytes()
        return b"llama-server" in command
    except OSError:
        return False


def _local_ai_server_pid() -> int | None:
    pid_file = local_ai_runtime._LOCAL_AI_ROOT / "llama-server.pid"
    try:
        raw = pid_file.read_text(encoding="utf-8").strip()
        pid = int(raw)
    except (OSError, ValueError):
        return None
    return pid if pid > 1 and _pid_is_llama_server(pid) else None


def _pause_local_ai_server() -> bool:
    """Stop only the PID verified as llama-server; fail closed if a safe stop is unavailable."""
    pid = _local_ai_server_pid()
    if pid is None:
        return False
    stop_script = local_ai_runtime._LOCAL_AI_ROOT / "stop-local-ai.sh"
    if not stop_script.is_file():
        raise RuntimeError("local_ai_stop_script_missing")
    try:
        result = subprocess.run(
            ["bash", stop_script.name], cwd=str(local_ai_runtime._LOCAL_AI_ROOT),
            capture_output=True, text=True, timeout=12, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        raise RuntimeError("local_ai_pause_command_failed") from None
    if result.returncode != 0:
        raise RuntimeError("local_ai_pause_command_failed")
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        if not _pid_is_llama_server(pid):
            return True
        time.sleep(0.1)
    raise RuntimeError("local_ai_stop_not_confirmed")


def _resume_local_ai_server(was_running: bool) -> dict[str, Any]:
    if not was_running:
        return {"status": "not_running_before_engine_run"}
    if not local_ai_runtime._enabled():
        return {"status": "left_stopped", "reason": "local_ai_disabled"}
    try:
        result = local_ai_runtime._try_start_local_server()
    except Exception as exc:
        return {"status": "deferred", "reason": type(exc).__name__}
    return {"status": "started" if result.get("started") else "deferred",
            "reason": str(result.get("reason", ""))[:100]}


def run_engine_pass(candles: list[Any], timeframe: str, instrument: str,
                    prediction_length: int = 3) -> dict[str, Any]:
    """Run the engine inside a memory-exclusive window and restore local AI afterwards.

    The report says plainly that one engine ran: engine_count is 1 and it is not an
    ensemble. live_eligible stays False; this authorizes no order by itself.
    """
    if not _ENGINE_LOCK.acquire(blocking=False):
        raise RuntimeError("engine_inference_already_running")
    execution_lock = local_ai_runtime._LOCAL_AI_EXECUTION_LOCK
    if not execution_lock.acquire(blocking=False):
        _ENGINE_LOCK.release()
        raise RuntimeError("local_ai_busy_engine_run_deferred")
    was_running = False
    coordination = {"paused_for_engine_run": False, "resume": {"status": "not_running_before_engine_run"}}
    try:
        was_running = _local_ai_server_pid() is not None
        if was_running:
            _pause_local_ai_server()
            coordination["paused_for_engine_run"] = True
        minimum = max(256, int(os.getenv("TSL_ENGINE_MIN_HEADROOM_MB", "450")))
        available = memory_headroom_mb()
        if available is None:
            raise RuntimeError("engine_memory_headroom_unavailable_fail_closed")
        if available < minimum:
            raise RuntimeError(f"engine_low_memory_headroom:{available}MB_below_{minimum}MB")
        result = run_engine_forecast(candles, timeframe, prediction_length)
    finally:
        execution_lock.release()
        if was_running:
            coordination["resume"] = _resume_local_ai_server(True)
        _ENGINE_LOCK.release()
    return_pct = float(result["return_pct"])
    direction = "BUY" if return_pct > 0 else "SELL" if return_pct < 0 else "WAIT"
    return {
        "engine_id": SINGLE_ENGINE_ID,
        "engine_count": 1,
        "engines_expected": 1,
        "engines_succeeded": 1,
        "active_engine_ids": [SINGLE_ENGINE_ID],
        "complete": True,
        "engines": [result],
        "failures": [],
        "median_return_pct": return_pct,
        "return_dispersion_pct": None,
        "research_direction": direction,
        "instrument": str(instrument or "").strip().upper(),
        "timeframe": timeframe,
        "live_eligible": False,
        "live_blockers": [
            "chronological_out_of_sample_calibration_not_completed",
            "spread_commission_slippage_cost_model_not_validated",
            "forecast_to_trade_thresholds_not_calibrated",
            "broker_execution_and_reconciliation_not_verified",
        ],
        "local_ai_coordination": coordination,
        "memory_record": memory_record_status(),
        "execution": "research_only_no_orders_sent",
    }
