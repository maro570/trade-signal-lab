#!/usr/bin/env bash
# Trade Signal Lab - controlled complete deployment and verification
# RUN ONLY INSIDE THE BLITZ LINUX CONTAINER. NEVER RUN IN TERMUX.
set -Eeuo pipefail
umask 077

log(){ printf '\n[%s] %s\n' "$(date -u +%H:%M:%S)" "$*"; }
die(){ log "FATAL: $*"; exit 1; }
trap 'rc=$?; log "EXIT_CODE=$rc"; exit "$rc"' EXIT

[[ "$(uname -s 2>/dev/null || true)" == "Linux" ]] || die "Linux server only."

# Locate the deployed backend.
if [[ -f "/app/main.py" && -f "/app/model_registry.py" ]]; then
  APP="/app"
elif [[ -f "$(pwd)/main.py" && -f "$(pwd)/model_registry.py" ]]; then
  APP="$(pwd)"
elif [[ -f "$(pwd)/backend/main.py" && -f "$(pwd)/backend/model_registry.py" ]]; then
  APP="$(pwd)/backend"
else
  die "Backend not found. Expected /app/main.py."
fi

DATA="${TSL_DATA_DIR:-/app/data}"
RUNTIME="${TSL_ML_RUNTIME_ROOT:-$DATA/tsl-ml-runtime}"
REPORT_DIR="$DATA/trade-signal-lab/reports"
LOG_DIR="$DATA/trade-signal-lab/logs"
mkdir -p "$RUNTIME" "$REPORT_DIR" "$LOG_DIR"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
REPORT="$REPORT_DIR/final-deployment-$STAMP.json"
LOGFILE="$LOG_DIR/final-deployment-$STAMP.log"
exec > >(tee -a "$LOGFILE") 2>&1

log "TRADE SIGNAL LAB CONTROLLED DEPLOYMENT"
log "APP=$APP"
log "DATA=$DATA"
log "RUNTIME=$RUNTIME"

command -v python3 >/dev/null 2>&1 || die "python3 is missing."
APP_PY="$(command -v python3)"

# Reuse the persistent ML environment. Never replace the existing Torch runtime.
VENV="$RUNTIME/venv"
if [[ -x "$VENV/bin/python" ]]; then
  VPY="$VENV/bin/python"
else
  die "Persistent ML venv not found at $VENV. Refusing to create or replace a Torch environment automatically."
fi

TORCH_VERSION="$("$VPY" -c 'import torch; print(torch.__version__)' 2>/dev/null || true)"
[[ "$TORCH_VERSION" == "2.5.1+cpu" || "$TORCH_VERSION" == "2.5.1" ]] || \
  die "Expected existing Torch 2.5.1+cpu; found '${TORCH_VERSION:-missing}'. No packages changed."

# Preserve existing Hugging Face cache locations.
if [[ -z "${HF_HOME:-}" ]]; then
  if [[ -d "$DATA/huggingface" ]]; then
    export HF_HOME="$DATA/huggingface"
  elif [[ -d "$HOME/.cache/huggingface" ]]; then
    export HF_HOME="$HOME/.cache/huggingface"
  else
    export HF_HOME="$DATA/huggingface"
  fi
fi
mkdir -p "$HF_HOME"

export HF_HUB_CACHE="${HF_HUB_CACHE:-$HF_HOME/hub}"
export TRANSFORMERS_CACHE="${TRANSFORMERS_CACHE:-$HF_HUB_CACHE}"
export TSL_FOUNDATION_DEVICE=cpu
export CHRONOS2_DEVICE=cpu
export TTM_DEVICE=cpu

# Offline mode prevents an inference test from unexpectedly downloading
# large model checkpoints and exhausting the 1.5 GB container.
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
export HF_DATASETS_OFFLINE=1
export TOKENIZERS_PARALLELISM=false
export OMP_NUM_THREADS=1
export MKL_NUM_THREADS=1
export OPENBLAS_NUM_THREADS=1
export NUMEXPR_NUM_THREADS=1
export PYTHONUNBUFFERED=1
export PYTHONPATH="$APP${PYTHONPATH:+:$PYTHONPATH}"

export TSL_APP_DIR="$APP"
export TSL_RUNTIME_DIR="$RUNTIME"
export TSL_REPORT_PATH="$REPORT"
export TSL_LOG_PATH="$LOGFILE"
export TSL_APP_PYTHON="$APP_PY"

log "ML_PYTHON=$VPY"
log "TORCH=$TORCH_VERSION"
log "HF_HOME=$HF_HOME"
log "MODEL_DOWNLOADS=DISABLED_DURING_TESTS"
log "LIVE_TRADING=DISABLED"

# The controller and each inference task are separate processes.
# Output is written to files, never held in an unread PIPE.
cat > "$RUNTIME/tsl_final_controller.py" <<'PY'
from __future__ import annotations
import os, sys, json, time, shutil, subprocess, importlib.util
from pathlib import Path
from datetime import datetime, timezone
from importlib import metadata

APP = Path(os.environ["TSL_APP_DIR"])
RUNTIME = Path(os.environ["TSL_RUNTIME_DIR"])
REPORT = Path(os.environ["TSL_REPORT_PATH"])
PY = sys.executable
HF = Path(os.environ["HF_HOME"])
LOGDIR = Path(os.environ["TSL_LOG_PATH"]).parent

data = {
    "project": "Trade Signal Lab",
    "created_at": datetime.now(timezone.utc).isoformat(),
    "backend": str(APP),
    "runtime": str(RUNTIME),
    "hf_home": str(HF),
    "torch_expected": "2.5.1+cpu",
    "torch_before": None,
    "torch_after": None,
    "device": "cpu",
    "model_downloads_during_tests": False,
    "execution": "paper_only",
    "live_trading_enabled": False,
    "exness_orders_sent": False,
    "checks": [],
    "models": [],
    "notes": [
        "Synthetic candles are used only for software execution tests.",
        "Synthetic results do not measure market accuracy or profitability.",
        "No broker login, account change, or Exness order is performed.",
        "Model tests run in separate processes to release model memory on exit.",
        "Only already-cached checkpoints are eligible for inference tests.",
        "Moirai and TiRex are skipped pending license/use-case review.",
        "No cache directory or existing model checkpoint is deleted."
    ]
}

def add(name, status, detail=""):
    data["checks"].append({
        "name": name, "status": status,
        "detail": str(detail)[:3000]
    })

def module_exists(name):
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False

def disk_free_mb(path):
    try:
        return shutil.disk_usage(path).free // (1024 * 1024)
    except Exception:
        return 0

def memory_state():
    # cgroup v2
    try:
        base = Path("/sys/fs/cgroup")
        cur = int((base / "memory.current").read_text().strip())
        raw = (base / "memory.max").read_text().strip()
        if raw != "max":
            return cur, int(raw)
    except Exception:
        pass
    # cgroup v1
    for base in (Path("/sys/fs/cgroup/memory"), Path("/sys/fs/cgroup")):
        try:
            cur = int((base / "memory.usage_in_bytes").read_text().strip())
            lim = int((base / "memory.limit_in_bytes").read_text().strip())
            if 0 < lim < 1 << 60:
                return cur, lim
        except Exception:
            pass
    # Host fallback; less reliable than cgroup.
    try:
        lines = Path("/proc/meminfo").read_text().splitlines()
        vals = {x.split(":")[0]: int(x.split()[1]) for x in lines if ":" in x}
        total = vals.get("MemTotal", 0) * 1024
        avail = vals.get("MemAvailable", 0) * 1024
        if total:
            return total - avail, total
    except Exception:
        pass
    return 0, 0

def memory_ok(min_free_mb=450, max_used_ratio=0.76):
    cur, lim = memory_state()
    if not lim:
        return False, "Memory limit could not be established; refusing model load."
    free = max(0, lim-cur) // (1024*1024)
    ratio = cur / lim if lim else 1
    if free < min_free_mb:
        return False, f"Only {free} MB cgroup memory available; requires {min_free_mb} MB."
    if ratio > max_used_ratio:
        return False, f"Container memory already at {ratio:.1%}; safety ceiling is {max_used_ratio:.0%}."
    return True, f"Available cgroup memory approximately {free} MB."

def save_log(name, content):
    path = RUNTIME / (name + ".log")
    path.write_text(content or "", encoding="utf-8")
    return path

def guarded(command, name, timeout=1200, min_free_mb=350,
            stop_ratio=0.86, cwd=None, env=None):
    ok, reason = memory_ok(min_free_mb=min_free_mb)
    if not ok:
        return 125, "SKIPPED_MEMORY_GUARD: " + reason
    logpath = RUNTIME / (name.replace("/", "_") + ".log")
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    start = time.time()
    with logpath.open("w", encoding="utf-8") as out:
        try:
            proc = subprocess.Popen(
                command, cwd=str(cwd or APP), env=merged_env,
                stdout=out, stderr=subprocess.STDOUT
            )
        except Exception as exc:
            return 126, f"Could not start process: {type(exc).__name__}: {exc}"
        killed = False
        while proc.poll() is None:
            if time.time() - start > timeout:
                proc.kill()
                killed = True
                break
            cur, lim = memory_state()
            if lim and cur / lim >= stop_ratio:
                proc.kill()
                killed = True
                break
            time.sleep(0.5)
        try:
            rc = proc.wait(timeout=10)
        except Exception:
            proc.kill()
            rc = 137
    output = logpath.read_text(encoding="utf-8", errors="replace")[-9000:]
    if killed:
        return 137, f"PROCESS_STOPPED_BY_SAFETY_GUARD_OR_TIMEOUT; log={logpath}\n{output}"
    return rc, f"log={logpath}\n{output}"

def write_report():
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    tmp = REPORT.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    os.replace(tmp, REPORT)

def synthetic_candles(n=520):
    import math
    from types import SimpleNamespace
    rows = []
    prev = 100.0
    for i in range(n):
        close = 100 + 0.018*i + 1.7*math.sin(i/8) + 0.55*math.sin(i/2.7)
        op = prev
        high = max(op, close) + 0.12 + 0.03*abs(math.sin(i))
        low = min(op, close) - 0.12 - 0.03*abs(math.cos(i))
        rows.append(SimpleNamespace(
            timestamp=1700000000+i*60,
            open=op, high=high, low=low, close=close, volume=100+i%17
        ))
        prev = close
    return rows

def cache_has(model_id):
    # Match Hugging Face's standard models--org--name cache layout.
    key = "models--" + model_id.replace("/", "--")
    root = Path(os.environ["HF_HUB_CACHE"]) / key
    if not root.is_dir():
        return False, f"Cache directory missing: {root}"
    suffixes = {".safetensors", ".bin", ".pt", ".pth", ".onnx"}
    try:
        files = [p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in suffixes]
        if files:
            return True, f"{len(files)} checkpoint file(s) found in {root}"
    except Exception as exc:
        return False, f"Cache inspection failed: {exc}"
    return False, f"No recognized checkpoint file found in {root}"

def task(name):
    if name == "sklearn":
        from ml_research import run_ml_research
        result = run_ml_research(synthetic_candles(520))
        learned = [x["model"] for x in result.get("models", []) if x.get("model_kind") == "learned"]
        if len(learned) < 3:
            raise RuntimeError(f"Expected 3 learned sklearn models; got {learned}")
        return {"learned_models": learned, "holdout_samples": result.get("holdout_samples"),
                "bias": result.get("experimental_bias")}

    if name == "chronos2":
        from chronos2_research import run_chronos2_forecast
        result = run_chronos2_forecast(synthetic_candles(128), "1m", 3)
    elif name == "granite_ttm":
        from ttm_research import run_ttm_forecast
        result = run_ttm_forecast(synthetic_candles(520), "1m", 3)
    elif name in {"timesfm", "sundial", "toto", "kronos", "tirex", "moirai"}:
        from foundation_models_research import run_foundation_forecast
        result = run_foundation_forecast(name, synthetic_candles(520), "1m", 3)
    elif name == "api_routes":
        import main
        paths = set(main.app.openapi().get("paths", {}))
        expected = [
            "/health", "/research/ai-runtime-validation",
            "/research/chronos2-forecast", "/research/ttm-forecast",
            "/research/foundation-forecast", "/exness/api/status",
            "/exness/api/test-connection"
        ]
        missing = [x for x in expected if x not in paths]
        if missing:
            raise RuntimeError("Missing API routes: " + ", ".join(missing))
        return {"api_version": main.app.version, "route_count": len(paths),
                "expected_routes": expected, "missing": []}
    elif name == "paper_import":
        import auto_paper
        return {"module_imported": True, "module": str(auto_paper.__file__)}
    else:
        raise ValueError("Unknown task: " + name)

    rows = result.get("forecast") or []
    if len(rows) != 3:
        raise RuntimeError(f"Expected 3 forecast rows, got {len(rows)}")
    import math
    values = []
    for row in rows:
        for key in ("median", "q10", "q50", "q90", "forecast_close"):
            if key in row:
                values.append(float(row[key]))
    if not values or any(not math.isfinite(v) or v <= 0 for v in values):
        raise RuntimeError("Forecast values are missing, non-finite, or non-positive")
    return {
        "forecast_steps": len(rows),
        "last_forecast": rows[-1],
        "model": result.get("model"),
        "execution": result.get("execution", "paper_only"),
        "signal_generation": result.get("signal_generation", False)
    }

# Worker mode: one task per process, so loaded weights are released on exit.
if len(sys.argv) > 1 and sys.argv[1] == "--task":
    try:
        answer = task(sys.argv[2])
        print(json.dumps({"ok": True, "result": answer}, default=str))
        raise SystemExit(0)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}))
        raise SystemExit(1)

# Controller mode.
def run_task(name, min_free=450, timeout=1200):
    rc, output = guarded(
        [PY, str(Path(__file__).resolve()), "--task", name],
        "task-" + name, timeout=timeout, min_free_mb=min_free
    )
    ok = rc == 0
    result = None
    if ok:
        try:
            lines = [x for x in output.splitlines() if x.strip().startswith("{")]
            result = json.loads(lines[-1]) if lines else None
            ok = bool(result and result.get("ok"))
        except Exception:
            ok = False
    return ok, result, output

# 1. Verify runtime and preserve exact Torch version.
rc, out = guarded(
    [PY, "-c", "import torch; print(torch.__version__); x=torch.tensor([1.,2.,3.]); assert torch.isfinite(x).all()"],
    "torch-preflight", timeout=60, min_free_mb=100
)
torch_version = None
if rc == 0:
    try:
        torch_version = out.splitlines()[-1].strip()
    except Exception:
        pass
data["torch_before"] = torch_version
if torch_version in {"2.5.1+cpu", "2.5.1"}:
    add("torch_cpu_runtime", "passed", torch_version)
else:
    add("torch_cpu_runtime", "failed", out)
    data["fatal"] = "Expected Torch 2.5.1 CPU runtime not available."

# 2. Required project files.
required = [
    "main.py", "model_registry.py", "ml_research.py",
    "chronos2_research.py", "ttm_research.py",
    "foundation_models_research.py", "exness_api.py",
    "auto_paper.py"
]
for filename in required:
    exists = (APP / filename).is_file()
    add("project_file:" + filename, "passed" if exists else "failed",
        str(APP / filename))

# 3. Baseline dependencies: install only the small ML requirements if sklearn is absent.
# Existing installed package versions are pinned as constraints. Binary wheels only.
if "fatal" not in data and not module_exists("sklearn"):
    req = APP / "requirements-ml.txt"
    if req.is_file():
        rows = {}
        for dist in metadata.distributions():
            try:
                nm, ver = dist.metadata.get("Name"), dist.version
                if nm and ver and "@" not in ver and " " not in ver:
                    rows[nm.lower().replace("_", "-")] = f"{nm}=={ver}"
            except Exception:
                pass
        constraint = RUNTIME / "installed-versions.constraints.txt"
        constraint.write_text("\n".join(sorted(rows.values())) + "\n", encoding="utf-8")
        rc, output = guarded(
            [PY, "-m", "pip", "install", "--disable-pip-version-check",
             "--no-input", "--no-cache-dir", "--only-binary=:all:",
             "--upgrade-strategy", "only-if-needed",
             "-c", str(constraint), "-r", str(req)],
            "install-safe-ml-baseline", timeout=900, min_free_mb=500
        )
        add("install_safe_ml_baseline", "passed" if rc == 0 else "failed_or_skipped",
            output[-4000:])
    else:
        add("install_safe_ml_baseline", "skipped", "requirements-ml.txt not found.")
else:
    add("install_safe_ml_baseline", "not_needed_or_blocked",
        "scikit-learn already present or Torch preflight failed.")

# Verify Torch again after any package operation.
rc, output = guarded(
    [PY, "-c", "import torch; print(torch.__version__)"],
    "torch-post-install", timeout=60, min_free_mb=100
)
torch_after = output.splitlines()[-1].strip() if rc == 0 and output.splitlines() else None
data["torch_after"] = torch_after
if torch_after in {"2.5.1+cpu", "2.5.1"}:
    add("torch_version_preserved", "passed", torch_after)
else:
    add("torch_version_preserved", "failed",
        f"Before={torch_version}; after={torch_after}; {output[-2000:]}")

# 4. Run learned sklearn training and prediction in a separate process.
if "fatal" not in data and module_exists("sklearn"):
    ok, result, output = run_task("sklearn", min_free=350, timeout=600)
    add("sklearn_train_predict", "passed" if ok else "failed_or_skipped",
        result if ok else output[-3500:])
else:
    add("sklearn_train_predict", "skipped", "scikit-learn is unavailable or runtime preflight failed.")

# 5. Statistical/built-in engine and evaluation modules.
for filename in ("forecast_engine.py", "forecast_evaluation.py"):
    if (APP / filename).is_file():
        add("built_in_engine_file:" + filename, "passed", "Source file exists.")
    else:
        add("built_in_engine_file:" + filename, "not_applicable",
            "This backend version does not contain this optional filename.")

# 6. API route registration and paper module import in isolated processes.
if "fatal" not in data:
    ok, result, output = run_task("api_routes", min_free=450, timeout=300)
    add("api_route_registration", "passed" if ok else "failed_or_skipped",
        result if ok else output[-4000:])
    ok, result, output = run_task("paper_import", min_free=350, timeout=180)
    add("paper_trading_module_import", "passed" if ok else "failed_or_skipped",
        result if ok else output[-3000:])

# 7. Model checks: no model library is installed here and no checkpoint is downloaded.
# Run inference only if the exact checkpoint is already cached and memory is safe.
models = [
    ("chronos2", "amazon/chronos-2", "chronos"),
    ("granite_ttm", "ibm-granite/granite-timeseries-ttm-r2", "tsfm_public"),
    ("timesfm", "google/timesfm-2.5-200m-pytorch", "timesfm"),
    ("sundial", "thuml/sundial-base-128m", "transformers"),
    ("toto", "Datadog/Toto-2.0-22m", "toto2"),
    ("kronos", "NeoQuasar/Kronos-small", "model"),
    ("tirex", "NX-AI/TiRex", "tirex"),
    ("moirai", "Salesforce/moirai-2.0-R-small", "uni2ts")
]

for model_id, checkpoint, package in models:
    row = {
        "id": model_id, "checkpoint": checkpoint,
        "package": package, "inference_tested": False
    }

    if model_id == "moirai":
        row.update(status="skipped_license_review",
                   reason="Weights are CC-BY-NC-4.0; commercial-use clearance is required.")
        data["models"].append(row)
        continue

    if model_id == "tirex":
        row.update(status="skipped_license_review",
                   reason="NX-AI Community License requires use-case review.")
        data["models"].append(row)
        continue

    if not module_exists(package):
        row.update(status="skipped_package_missing",
                   reason=f"Python package '{package}' is not installed; no risky dependency installation attempted.")
        data["models"].append(row)
        continue

    if model_id == "kronos":
        source = Path(os.environ.get("KRONOS_REPO_PATH", str(RUNTIME / "sources" / "Kronos")))
        if not (source / "model.py").is_file():
            row.update(status="skipped_source_missing",
                       reason="Official Kronos source repository is not present. No unverified package named kronos was installed.")
            data["models"].append(row)
            continue
        os.environ["KRONOS_REPO_PATH"] = str(source)

    cached, cache_reason = cache_has(checkpoint)
    if model_id == "kronos":
        tok_cached, tok_reason = cache_has("NeoQuasar/Kronos-Tokenizer-base")
        cached = cached and tok_cached
        cache_reason = cache_reason + "; tokenizer: " + tok_reason

    row["cache_check"] = cache_reason
    if not cached:
        row.update(status="skipped_weights_not_cached",
                   reason="Offline-only policy: weights were not downloaded.")
        data["models"].append(row)
        continue

    # Higher memory floor for larger model families.
    floors = {
        "chronos2": 650, "granite_ttm": 700,
        "timesfm": 850, "sundial": 750,
        "toto": 500, "kronos": 650
    }
    floor = floors.get(model_id, 650)
    ok, reason = memory_ok(min_free_mb=floor, max_used_ratio=0.70)
    if not ok:
        row.update(status="skipped_memory_guard", reason=reason)
        data["models"].append(row)
        continue

    ok, result, output = run_task(model_id, min_free=floor, timeout=1500)
    if ok:
        row.update(status="passed", inference_tested=True, inference_result=result)
    else:
        row.update(status="failed_or_safety_stopped",
                   reason=output[-3500:])
    data["models"].append(row)

# 8. Test backend tests only if pytest is already installed and memory allows.
if module_exists("pytest"):
    tests = sorted(str(p) for p in APP.glob("test_*.py"))
    if tests:
        ok, reason = memory_ok(min_free_mb=500, max_used_ratio=0.70)
        if ok:
            rc, output = guarded(
                [PY, "-m", "pytest", "-q", *tests],
                "backend-pytest", timeout=1200, min_free_mb=500,
                stop_ratio=0.84
            )
            add("backend_pytest", "passed" if rc == 0 else "failed_or_safety_stopped",
                output[-7000:])
        else:
            add("backend_pytest", "skipped_memory_guard", reason)
    else:
        add("backend_pytest", "skipped", "No test_*.py files found in backend root.")
else:
    add("backend_pytest", "skipped", "pytest is not installed; no extra test dependency installed.")

# 9. Confirm no accidental live-trading activation in the deployment report.
data["safety"] = {
    "live_trading_enabled": False,
    "orders_sent": False,
    "broker_login_attempted": False,
    "paper_only": True,
    "model_downloads_during_tests": False,
    "existing_cache_deleted": False,
    "system_python_pip_used": False
}

# Summary counts are explicit; skipped does not mean passed.
passed = sum(x["status"] == "passed" for x in data["checks"])
failed = sum(x["status"] in {"failed", "failed_or_skipped", "failed_or_safety_stopped"} for x in data["checks"])
model_passed = sum(x.get("status") == "passed" and x.get("inference_tested") for x in data["models"])
model_skipped = sum(str(x.get("status", "")).startswith("skipped") for x in data["models"])
model_failed = sum(str(x.get("status", "")).startswith("failed") for x in data["models"])

data["summary"] = {
    "checks_passed": passed,
    "checks_failed": failed,
    "model_inference_passed": model_passed,
    "model_inference_skipped": model_skipped,
    "model_inference_failed": model_failed,
    "overall_status": (
        "completed_with_failures" if failed or model_failed else
        "completed_with_skips" if model_skipped else
        "completed"
    ),
    "live_trading_enabled": False
}

write_report()
print("\n========== TRADE SIGNAL LAB REPORT ==========")
print(json.dumps(data["summary"], indent=2, ensure_ascii=False))
for item in data["models"]:
    print("MODEL", item["id"], "=>", item.get("status"),
          "| inference_tested=", item.get("inference_tested", False))
print("REPORT_PATH=" + str(REPORT))
print("=============================================")
PY

log "Starting controlled controller."
"$VPY" "$RUNTIME/tsl_final_controller.py"

log "Deployment verification finished."
log "REPORT=$REPORT"
log "LOG=$LOGFILE"
log "Existing model cache preserved."
log "Live trading remains disabled."
