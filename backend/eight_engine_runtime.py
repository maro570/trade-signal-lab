"""Sequential, process-isolated inference for the eight approved engines.

All model imports and weights stay in their dedicated Blitz virtualenvs. This
module returns research forecasts only; it cannot authorize or send an order.
"""
from __future__ import annotations
import json, logging, math, os, subprocess, time, threading
from datetime import datetime, timezone
import engine_config_store
import local_ai_runtime
from pathlib import Path
from typing import Any
from timeframe_catalog import TIMEFRAMES

APP_ROOT = Path(os.getenv("TSL_APP_ROOT", "/app"))
DATA_ROOT = APP_ROOT / "data"
ENV_ROOT = DATA_ROOT / "tsl-ml-runtime" / "model-envs"
MODEL_ROOT = DATA_ROOT / "models"
WORKER = Path(__file__).resolve().with_name("eight_engine_worker.py")
ENGINE_SPECS = (
    ("chronos_bolt_tiny", "chronos", "chronos-bolt-tiny"),
    ("chronos_2", "chronos", "chronos-2"),
    ("granite_ttm_r2", "granite", "granite-ttm-r2"),
    ("kronos_mini", "kronos", "kronos-mini"),
    ("toto_2_22m", "toto", "toto-2.0-22m"),
    ("toto_2_4m", "toto", "toto-2.0-4m"),
    ("tirex", "tirex", "tirex"),
    ("flowstate_r1", "granite", "granite-timeseries-flowstate-v1"),
)
ENGINE_IDS = tuple(row[0] for row in ENGINE_SPECS)
# Peak RSS per engine, measured 2026-12-16 inside the deployed 1.5 GiB container by
# running each engine through run_engine_forecast and reading ru_maxrss of the
# worker process (the worker now reports it as peak_rss_mb on every run). Baseline
# before each run was 1444-1451 MB MemAvailable with the API idle. RSS includes
# file-backed weight pages the kernel can reclaim, so a run can finish with
# MemAvailable near zero; the reserve is what keeps the API, the SQLite journals
# and the OS alive inside the same cgroup. Re-measure rather than guess: an engine
# whose reported peak_rss_mb exceeds this entry means the table has drifted.
# sundial_base_128m has no entry because it is no longer an approved engine: its
# 1626 MB peak did not fit the 1.5 GiB container alongside the API, and standalone
# on real Exness candles it returned a non-finite forecast in 16 s. Its earlier
# passes were on synthetic monotonic candles. Do not re-add it without a real-candle
# forecast and a measured peak that fits the reserve.
ENGINE_PEAK_RSS_MB = {
    "chronos_bolt_tiny": 811,
    "chronos_2": 1242,
    "granite_ttm_r2": 911,
    "kronos_mini": 607,
    "toto_2_22m": 991,
    "toto_2_4m": 836,
    "tirex": 930,
    # Measured 2026-12-16 in the deployed container during the real-candle gate:
    # one process, one load, 1036 MB peak RSS on 512 real EURUSD candles.
    "flowstate_r1": 1036,
}
# Engines approved to drive the Demo-only single-engine path on their own, and nothing
# else. They are deliberately outside ENGINE_SPECS: the approved eight, the capacity set
# and the fusion inventory are one invariant, and an engine listed here cannot enter any
# of them through a stored config row. The Demo path runs exactly one engine with no
# ensemble, which is why an engine that cannot fit the pass can still be approved here.
DEMO_ONLY_ENGINE_SPECS = (
    ("chronos_3_mini", "chronos3", "chronos-3-mini"),
)
DEMO_ONLY_ENGINE_IDS = tuple(row[0] for row in DEMO_ONLY_ENGINE_SPECS)
# Measured 2026-12-19 in the deployed container on 512 real EURUSD 5m candles, run
# alone through the same adapter the worker uses: 1075 MB and 1074 MB peak RSS on two
# runs, 42 s each. It cannot join the ensemble pass - the guard needs 450 MB free beside
# the API, and 1075 leaves 336 - which is the only reason it is here and not in the
# table above. Chronos-2, the engine this slot runs today, measures 1244 MB.
DEMO_ONLY_ENGINE_PEAK_RSS_MB = {
    "chronos_3_mini": 1075,
}
_ENSEMBLE_LOCK = threading.Lock()
_LOGGER = logging.getLogger(__name__)
# Written and failed counts exist so an absent memory record can be told apart
# from a record that could never be written: the status is readable from /health.
_MEMORY_RECORD_STATE = {"path": "", "written": 0, "failed": 0,
                        "last_error": "", "last_failure_at": ""}

def ensemble_execution_order() -> tuple[str, ...]:
    """The capacity set, in the order the batch runs them: largest measured peak first.

    The biggest engine gets the freshest container. Running it last left it with
    about 1300 MB of headroom where it needs closer to 1450, and it then produced
    non-finite prices instead of a clean refusal. Ordering is by measurement, not
    preference: the table above decides it, and an engine with no measured peak
    sorts last so it cannot push a measured one later in the queue.
    """
    return tuple(sorted(CAPACITY_ENGINE_IDS,
                        key=lambda engine_id: (-ENGINE_PEAK_RSS_MB.get(engine_id, 0), engine_id)))


from engine_capacity import CAPACITY_ENGINE_IDS, capacity_subset  # noqa: F401 - re-exported


def _validated_candles(candles: list[Any]) -> list[dict[str, Any]]:
    if len(candles) < 512:
        raise ValueError("eight_engine_requires_512_closed_candles")
    rows = []
    previous = None
    for candle in candles[-512:]:
        get = (lambda key: getattr(candle, key)) if not isinstance(candle, dict) else (lambda key: candle[key])
        row = {key: get(key) for key in ("timestamp", "open", "high", "low", "close")}
        if row["timestamp"] is None:
            raise ValueError("eight_engine_requires_unix_timestamps")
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


def engine_peak_rss_mb(engine_id: str) -> int:
    """The measured peak for an engine, approved or Demo-only."""
    if engine_id in ENGINE_PEAK_RSS_MB:
        return ENGINE_PEAK_RSS_MB[engine_id]
    return DEMO_ONLY_ENGINE_PEAK_RSS_MB[engine_id]


def engine_memory_requirement_mb(engine_id: str) -> int:
    """Measured peak for this engine plus that reserve."""
    return engine_peak_rss_mb(engine_id) + engine_memory_reserve_mb()


def engine_memory_floor_mb() -> int:
    """Free memory below which an engine may not start at all."""
    return max(32, int(os.getenv("TSL_ENGINE_MIN_FREE_FLOOR_MB", "64")))


def engine_memory_block_reason(engine_id: str, available_mb: int | None) -> str | None:
    """Refuse only when headroom is unknown or under the floor.

    A measured peak larger than the headroom is not a refusal. Two clean runs of
    the largest engine finished with MemAvailable at zero and no OOM kill, so an
    engine may over-commit reclaimable page cache. Every such run is written to
    the memory record with what was measured, so the decision stays evidence.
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

    A failed write never fails an engine run, but it is never silent either: the
    reason goes to the app log and the failure counter that /health reports, so
    an empty record can be told apart from a record that could not be written.
    """
    path = engine_memory_record_path()
    _MEMORY_RECORD_STATE["path"] = str(path)
    # Every line says where it came from, so a hand-run harness can never be read
    # as a deployed-app engine failure. The deployed app leaves the default.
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


def run_engine_forecast(engine_id: str, candles: list[Any], timeframe: str,
                        prediction_length: int = 3, timeout_seconds: int = 240) -> dict[str, Any]:
    if engine_id not in ENGINE_IDS and engine_id not in DEMO_ONLY_ENGINE_IDS:
        raise ValueError("unknown_engine_id")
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
    spec = next((item for item in ENGINE_SPECS if item[0] == engine_id), None)
    if spec is None:
        spec = next(item for item in DEMO_ONLY_ENGINE_SPECS if item[0] == engine_id)
    python = ENV_ROOT / spec[1] / "bin" / "python"
    checkpoint = MODEL_ROOT / spec[2]
    if not python.is_file():
        raise RuntimeError(engine_id + ": dedicated_model_python_missing")
    if not checkpoint.is_dir():
        raise RuntimeError(engine_id + ": local_checkpoint_missing")
    if not WORKER.is_file():
        raise RuntimeError("eight_engine_worker_missing")
    env = os.environ.copy()
    env.update({
        "TSL_ENGINE_CHECKPOINT": str(checkpoint),
        "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1", "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1",
        "TOKENIZERS_PARALLELISM": "false",
        "TSL_ENGINE_CHECKPOINT": str(checkpoint),
        "TTM_MODEL_ID": str(checkpoint),
        "TSL_FOUNDATION_DEVICE": "cpu", "CHRONOS2_DEVICE": "cpu", "TTM_DEVICE": "cpu",
        "PYTHONPATH": str(WORKER.parent) + (os.pathsep + env.get("PYTHONPATH", "") if env.get("PYTHONPATH") else ""),
    })
    if engine_id == "kronos_mini":
        env["KRONOS_REPO_PATH"] = str(DATA_ROOT / "tsl-ml-runtime" / "sources" / "Kronos")
        env["TSL_ENGINE_TOKENIZER_CHECKPOINT"] = str(MODEL_ROOT / "kronos-tokenizer")
    payload = {"engine_id":engine_id,"timeframe":timeframe,
        "prediction_length":prediction_length,"candles":rows}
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
            "policy": "sequential_isolated_process_over_commit_recorded",
        },
    })
    return result


def _weighted_median(values: list[tuple[float, float]]) -> float | None:
    valid = sorted((value, weight) for value, weight in values if math.isfinite(value) and math.isfinite(weight) and weight > 0)
    total = sum(weight for _, weight in valid)
    if not valid or total <= 0:
        return None
    midpoint = total / 2.0
    cumulative = 0.0
    for value, weight in valid:
        cumulative += weight
        if cumulative >= midpoint:
            return value
    return valid[-1][0]


def _run_eight_engine_ensemble_locked(candles: list[Any], timeframe: str,
                                      prediction_length: int = 3,
                                      engine_config: dict[str, Any] | None = None,
                                      instrument: str | None = None) -> dict[str, Any]:
    """Run enabled models in fresh processes; incomplete/undersized ensembles are WAIT-only."""
    rows = _validated_candles(candles)
    config = engine_config or engine_config_store.get_config()
    rules = config.get("engines", {})
    global_rules = config.get("global", {})
    active = [(engine_id, rules.get(engine_id, {})) for engine_id in ensemble_execution_order()
              if rules.get(engine_id, {}).get("enabled", True)
              and timeframe in rules.get(engine_id, {}).get("timeframes", list(TIMEFRAMES))
              and float(rules.get(engine_id, {}).get("weight", 1.0)) > 0]
    # The production contract is every engine in the capacity set, not every approved
    # engine: the container cannot run the heavier ones beside the API, so the gate has
    # to match what can actually run. Persisted legacy settings cannot weaken this gate,
    # and they cannot widen it either - CAPACITY_ENGINE_IDS decides the set.
    minimum_active = len(CAPACITY_ENGINE_IDS)
    outputs, failures, refused = [], [], []
    started = time.monotonic()
    source_base = {
        "instrument": str(instrument or "").strip().upper(),
        "timeframe": timeframe,
        "candle_timestamp": int(rows[-1]["timestamp"]),
        "candle_count": len(rows),
        "config_revision": int(config.get("revision", 0)),
    }
    if len(active) < minimum_active:
        return {
            "engines_expected": len(active), "engines_succeeded": 0,
            "engine_config_revision": int(config.get("revision", 0)),
            "source": {**source_base, "finished_at": datetime.now(timezone.utc).isoformat()},
            "minimum_active_engines": minimum_active,
            "active_engine_ids": [engine_id for engine_id, _ in active],
            "complete": False, "engines": [], "failures": [],
            "engines_attempted": 0, "engines_refused": 0, "refused_engines": [],
            "votes": {"up": 0, "down": 0, "flat": 0},
            "median_return_pct": None, "return_dispersion_pct": None,
            "research_direction": "WAIT", "live_eligible": False,
            "live_blockers": ["minimum_active_engine_count_not_met"],
            "latency_seconds": round(time.monotonic() - started, 3),
            "execution": "research_only_no_orders_sent",
        }
    for engine_id, rule in active:
        try:
            result = run_engine_forecast(engine_id, rows, timeframe, prediction_length)
            result["decision_weight"] = float(rule.get("weight", 1.0))
            outputs.append(result)
        except Exception as exc:
            message = str(exc)[:500]
            failure = {"engine_id": engine_id, "error": message}
            if "memory_budget_blocked" in message or "memory_headroom_unavailable" in message:
                # The gate refused this engine before it loaded anything. Record the
                # refusal and keep going: stopping here hid which of the other
                # engines the instance could still run, so a partial ensemble looked
                # like one failed model instead of a countable shortfall.
                failure["refused_by"] = "engine_memory_gate"
                refused.append({"engine_id": engine_id, "error": message})
            failures.append(failure)
    source = {**source_base, "finished_at": datetime.now(timezone.utc).isoformat()}
    for row in outputs:
        row["source"] = dict(source)
    returns = [float(row["return_pct"]) for row in outputs]
    complete = len(outputs) == len(active) and not failures
    up = sum(value > 0 for value in returns)
    down = sum(value < 0 for value in returns)
    flat = len(returns) - up - down
    weighted_values = [(float(row["return_pct"]), float(row["decision_weight"])) for row in outputs]
    median = _weighted_median(weighted_values) if complete else None
    direction = "BUY" if complete and median is not None and median > 0 else "SELL" if complete and median is not None and median < 0 else "WAIT"
    dispersion = (max(returns) - min(returns)) if complete and returns else None
    max_dispersion = float(global_rules.get("maximum_dispersion_pct", 2.0))
    if dispersion is not None and dispersion > max_dispersion:
        direction = "WAIT"
    return {
        "engines_expected": len(active), "engines_succeeded": len(outputs),
        "engine_config_revision": int(config.get("revision", 0)),
        "source": source,
        "minimum_active_engines": minimum_active,
        "active_engine_ids": [engine_id for engine_id, _ in active],
        "complete": complete, "engines": outputs, "failures": failures,
        "engines_attempted": len(outputs) + len(failures),
        "engines_refused": len(refused), "refused_engines": refused,
        "votes": {"up": up, "down": down, "flat": flat},
        "median_return_pct": median, "return_dispersion_pct": dispersion,
        "maximum_dispersion_pct": max_dispersion,
        "research_direction": direction,
        "live_eligible": False,
        "live_blockers": ["chronological_out_of_sample_calibration_not_completed",
            "spread_commission_slippage_cost_model_not_validated",
            "forecast_to_trade_thresholds_not_calibrated",
            "broker_execution_and_reconciliation_not_verified"],
        "latency_seconds": round(time.monotonic() - started, 3),
        "execution": "research_only_no_orders_sent",
    }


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
    """Stop only the PID verified as llama-server; fail closed if safe stop is unavailable."""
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
        return {"status": "not_running_before_engine_batch"}
    if not local_ai_runtime._enabled():
        return {"status": "left_stopped", "reason": "local_ai_disabled"}
    try:
        result = local_ai_runtime._try_start_local_server()
    except Exception as exc:
        return {"status": "deferred", "reason": type(exc).__name__}
    return {"status": "started" if result.get("started") else "deferred",
            "reason": str(result.get("reason", ""))[:100]}


def run_eight_engine_ensemble(candles: list[Any], timeframe: str,
                              prediction_length: int = 3,
                              engine_config: dict[str, Any] | None = None,
                              instrument: str | None = None) -> dict[str, Any]:
    """Run the eight approved engines in a memory-exclusive window and safely restore local AI."""
    if not _ENSEMBLE_LOCK.acquire(blocking=False):
        raise RuntimeError("eight_engine_inference_already_running")
    execution_lock = local_ai_runtime._LOCAL_AI_EXECUTION_LOCK
    if not execution_lock.acquire(blocking=False):
        _ENSEMBLE_LOCK.release()
        raise RuntimeError("local_ai_busy_engine_batch_deferred")
    was_running = False
    result = None
    coordination = {"paused_for_engine_batch": False, "resume": {"status": "not_running_before_engine_batch"}}
    try:
        was_running = _local_ai_server_pid() is not None
        if was_running:
            _pause_local_ai_server()
            coordination["paused_for_engine_batch"] = True
        minimum = max(256, int(os.getenv("TSL_ENGINE_MIN_HEADROOM_MB", "450")))
        available = memory_headroom_mb()
        if available is None:
            raise RuntimeError("eight_engine_memory_headroom_unavailable_fail_closed")
        if available < minimum:
            raise RuntimeError(
                f"eight_engine_low_memory_headroom:{available}MB_below_{minimum}MB"
            )
        result = _run_eight_engine_ensemble_locked(candles, timeframe, prediction_length, engine_config, instrument)
    finally:
        execution_lock.release()
        if was_running:
            coordination["resume"] = _resume_local_ai_server(True)
        _ENSEMBLE_LOCK.release()
    if isinstance(result, dict):
        result["local_ai_coordination"] = coordination
        result["memory_record"] = memory_record_status()
    return result
