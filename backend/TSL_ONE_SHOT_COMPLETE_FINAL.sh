#!/usr/bin/env bash
# Trade Signal Lab - safe server-side ML deployment and verification
# Run ONLY inside the Blitz Linux container, from /app or the backend project directory.
set -Eeuo pipefail
umask 077

log() { printf '\n[%s] %s\n' "$(date -u +%H:%M:%S)" "$*"; }
die() { log "FATAL: $*"; exit 1; }
trap 'rc=$?; log "EXIT=$rc"; exit "$rc"' ERR

[[ "$(uname -s 2>/dev/null || true)" == "Linux" ]] || die "This script is server-only. Do not run it in Termux/Android."

HERE="$(pwd)"
if [[ -f "$HERE/backend/main.py" ]]; then
  PROJECT_ROOT="$HERE"
  APP_DIR="$HERE/backend"
elif [[ -f "$HERE/main.py" && -f "$HERE/model_registry.py" ]]; then
  APP_DIR="$HERE"
  PROJECT_ROOT="$(dirname "$HERE")"
elif [[ -f "/app/main.py" && -f "/app/model_registry.py" ]]; then
  APP_DIR="/app"
  PROJECT_ROOT="/app"
else
  die "Cannot locate the Trade Signal Lab backend. Run from /app or the repository root."
fi

DATA="${TSL_DATA_DIR:-/app/data}"
RUNTIME="${TSL_ML_RUNTIME_ROOT:-$DATA/tsl-ml-runtime}"
VENV="$RUNTIME/venv"
REPORT_DIR="$DATA/trade-signal-lab/reports"
LOG_DIR="$DATA/trade-signal-lab/logs"
mkdir -p "$RUNTIME" "$REPORT_DIR" "$LOG_DIR"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
REPORT="$REPORT_DIR/complete-deployment-$STAMP.json"
LOGFILE="$LOG_DIR/complete-deployment-$STAMP.log"
exec > >(tee -a "$LOGFILE") 2>&1

log "TRADE SIGNAL LAB FINAL ONE-SHOT START"
log "PROJECT_ROOT=$PROJECT_ROOT"
log "APP_DIR=$APP_DIR"
log "DATA=$DATA"

command -v python3 >/dev/null 2>&1 || die "python3 is missing on Blitz"
APP_PY="$(command -v python3)"

RAM_MB="$(awk '/MemAvailable:/ {print int($2/1024)}' /proc/meminfo 2>/dev/null || echo 0)"
DISK_MB="$(df -Pm "$DATA" 2>/dev/null | awk 'NR==2 {print $4}' || echo 0)"
log "AVAILABLE_RAM_MB=$RAM_MB"
log "AVAILABLE_DISK_MB=$DISK_MB"

# Reuse the persistent ML venv. If absent, create one that inherits the already
# installed app-side Torch; all pip writes still go into the venv, never system Python.
if [[ ! -x "$VENV/bin/python" ]]; then
  HOST_TORCH="$($APP_PY -c 'import torch; print(torch.__version__)' 2>/dev/null || true)"
  [[ "$HOST_TORCH" == 2.5.1+cpu || "$HOST_TORCH" == 2.5.1 ]] || die "Persistent ML venv is missing and host Torch is not the expected 2.5.1 CPU build. Refusing to install/replace Torch."
  (( RAM_MB >= 1800 && DISK_MB >= 2500 )) || die "Persistent ML venv is missing and resources are too low to create it safely. No packages were installed."
  "$APP_PY" -m venv --system-site-packages "$VENV"
fi

VPY="$VENV/bin/python"
[[ -x "$VPY" ]] || die "ML virtual environment is not usable"
TORCH_VERSION="$($VPY -c 'import torch; print(torch.__version__)' 2>/dev/null || true)"
[[ "$TORCH_VERSION" == 2.5.1+cpu || "$TORCH_VERSION" == 2.5.1 ]] || die "Expected existing Torch 2.5.1+cpu; found '${TORCH_VERSION:-missing}'. Refusing to modify Torch."

# Persistent HF cache: preserve an explicitly configured cache or an existing cache.
if [[ -z "${HF_HOME:-}" ]]; then
  if [[ -d "$DATA/huggingface/hub" ]]; then
    export HF_HOME="$DATA/huggingface"
  elif [[ -d "$HOME/.cache/huggingface/hub" ]]; then
    export HF_HOME="$HOME/.cache/huggingface"
  else
    export HF_HOME="$DATA/huggingface"
  fi
fi
mkdir -p "$HF_HOME"
export HF_HUB_CACHE="$HF_HOME/hub"
export TRANSFORMERS_CACHE="$HF_HOME/hub"
export TSL_FOUNDATION_DEVICE=cpu CHRONOS2_DEVICE=cpu TTM_DEVICE=cpu
export PYTHONPATH="$APP_DIR${PYTHONPATH:+:$PYTHONPATH}"
export TSL_APP_DIR="$APP_DIR" TSL_PROJECT_ROOT="$PROJECT_ROOT"
export TSL_RUNTIME_DIR="$RUNTIME" TSL_REPORT_PATH="$REPORT"
export TSL_LOG_PATH="$LOGFILE" TSL_RAM_MB="$RAM_MB" TSL_DISK_MB="$DISK_MB"

log "ML_VENV=$VENV"
log "TORCH=$TORCH_VERSION"
log "HF_HOME=$HF_HOME"

# The embedded controller freezes currently installed package versions as pip constraints.
# This lets pip add missing dependencies but prevents it from upgrading/replacing Torch,
# NumPy, Transformers, or any other package already present in the runtime.
cat > "$RUNTIME/tsl_one_shot_controller.py" <<'PY'
from __future__ import annotations
import os, sys, json, time, shutil, subprocess, importlib.util
from pathlib import Path
from datetime import datetime, timezone
from importlib import metadata

APP = Path(os.environ["TSL_APP_DIR"])
RUNTIME = Path(os.environ["TSL_RUNTIME_DIR"])
REPORT = Path(os.environ["TSL_REPORT_PATH"])
PYTHON = sys.executable
PIP = [PYTHON, "-m", "pip"]
REPORT_DATA = {
    "project": "Trade Signal Lab",
    "created_at": datetime.now(timezone.utc).isoformat(),
    "project_root": os.environ.get("TSL_PROJECT_ROOT"),
    "backend_dir": str(APP),
    "runtime_dir": str(RUNTIME),
    "hf_home": os.environ.get("HF_HOME"),
    "torch_before": None,
    "torch_after": None,
    "device": "cpu",
    "execution": "paper_only",
    "live_trading_enabled": False,
    "network_downloads_enabled": True,
    "checks": [],
    "models": [],
    "licenses_skipped": [],
    "notes": [
        "All model forecasts use deterministic synthetic OHLC fixtures and do not represent trading performance.",
        "No live orders are sent; live trading remains disabled.",
        "Existing installed package versions are frozen as pip constraints during optional installs.",
        "No system-Python pip installation is performed.",
        "A successful synthetic inference test proves execution only, not forecast accuracy or profitability."
    ]
}

def add_check(name, status, detail=""):
    REPORT_DATA["checks"].append({"name": name, "status": status, "detail": str(detail)[:1600]})

def available(module):
    try: return importlib.util.find_spec(module) is not None
    except Exception: return False

def disk_free_mb(path):
    return shutil.disk_usage(path).free // (1024 * 1024)

def constraints_file():
    rows = {}
    for dist in metadata.distributions():
        try:
            name = dist.metadata.get("Name")
            version = dist.version
            if name and version and "@" not in version and " " not in version:
                rows[name.lower().replace("_", "-")] = f"{name}=={version}"
        except Exception:
            pass
    path = RUNTIME / "installed-versions.constraints.txt"
    path.write_text("\n".join(sorted(rows.values(), key=str.lower)) + "\n", encoding="utf-8")
    return path

def pip_install(requirement_file):
    req = APP / requirement_file
    if not req.is_file():
        return False, f"requirements file missing: {req}"
    constraint = constraints_file()
    cmd = PIP + ["install", "--disable-pip-version-check", "--no-input", "--no-cache-dir",
                 "--retries", "2", "--timeout", "45", "-c", str(constraint), "-r", str(req)]
    proc = subprocess.run(cmd, cwd=str(APP), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, timeout=2400)
    output = proc.stdout[-7000:]
    (RUNTIME / (req.stem + ".install.log")).write_text(output, encoding="utf-8")
    if proc.returncode != 0:
        return False, f"pip exit={proc.returncode}; {output[-2500:]}"
    # Hard guard: pip must not have changed the protected Torch build.
    try:
        import torch
        current = torch.__version__
    except Exception as exc:
        return False, f"Torch import failed after install: {type(exc).__name__}: {exc}"
    if current not in {"2.5.1+cpu", "2.5.1"}:
        return False, f"Torch version changed unexpectedly to {current}; stop and inspect environment"
    return True, output[-1500:]

def synthetic_candles(count=520):
    from types import SimpleNamespace
    out, prev = [], 100.0
    for i in range(count):
        close = 100.0 + 0.018*i + 1.7*__import__("math").sin(i/8.0) + 0.55*__import__("math").sin(i/2.7)
        op = prev
        hi = max(op, close) + 0.12 + 0.03*abs(__import__("math").sin(i))
        lo = min(op, close) - 0.12 - 0.03*abs(__import__("math").cos(i))
        out.append(SimpleNamespace(timestamp=1700000000+i*60, open=op, high=hi, low=lo,
                                   close=close, volume=100+i%17))
        prev = close
    return out

def run_model(model_id):
    candles = synthetic_candles(520)
    if model_id == "chronos2":
        from chronos2_research import run_chronos2_forecast
        result = run_chronos2_forecast(candles[-128:], "1m", 3)
    elif model_id == "granite_ttm":
        from ttm_research import run_ttm_forecast
        result = run_ttm_forecast(candles[-520:], "1m", 3)
    else:
        from foundation_models_research import run_foundation_forecast
        result = run_foundation_forecast(model_id, candles[-520:], "1m", 3)
    forecasts = result.get("forecast") or []
    if len(forecasts) != 3:
        raise RuntimeError(f"Expected 3 forecast steps, got {len(forecasts)}")
    # Verify returned numeric forecast values are finite and positive.
    import math
    values = []
    for row in forecasts:
        candidates = [v for k, v in row.items() if k in {"median", "forecast_close", "q10", "q50", "q90"}]
        values.extend(float(v) for v in candidates)
    if not values or any(not math.isfinite(v) or v <= 0 for v in values):
        raise RuntimeError("Forecast did not contain finite positive price values")
    return {"forecast_steps": len(forecasts), "sample_forecast": forecasts[-1],
            "model": result.get("model"), "license": result.get("weights_license") or result.get("model_weights_license"),
            "execution": result.get("execution"), "signal_generation": result.get("signal_generation", False)}

def install_and_infer(model_id, req_file, min_free_mb):
    row = {"id": model_id, "requirements_file": req_file, "inference_tested": False}
    free = disk_free_mb(Path(os.environ["HF_HOME"]))
    row["free_disk_before_mb"] = free
    if free < min_free_mb:
        row.update(status="skipped_low_disk", reason=f"requires at least {min_free_mb} MB free; found {free}")
        REPORT_DATA["models"].append(row); return
    ok, detail = pip_install(req_file)
    row["install_status"] = "passed" if ok else "failed"
    row["install_detail"] = detail
    if not ok:
        row.update(status="blocked_install_or_dependency_conflict")
        REPORT_DATA["models"].append(row); return
    try:
        test = run_model(model_id)
        row.update(status="passed", inference_tested=True, inference_test=test,
                    free_disk_after_mb=disk_free_mb(Path(os.environ["HF_HOME"])))
    except Exception as exc:
        row.update(status="failed_inference", inference_tested=True,
                    reason=f"{type(exc).__name__}: {str(exc)[:1200]}",
                    free_disk_after_mb=disk_free_mb(Path(os.environ["HF_HOME"])))
    REPORT_DATA["models"].append(row)

# Baseline environment and project files.
try:
    import torch
    REPORT_DATA["torch_before"] = torch.__version__
    if torch.__version__ not in {"2.5.1+cpu", "2.5.1"}:
        raise RuntimeError(f"Expected Torch 2.5.1 CPU, found {torch.__version__}")
    t = torch.tensor([1.0, 2.0, 3.0])
    add_check("torch_cpu_tensor", "passed" if bool(torch.isfinite(t).all()) else "failed", torch.__version__)
except Exception as exc:
    add_check("torch_cpu_tensor", "failed", f"{type(exc).__name__}: {exc}")
    REPORT_DATA["fatal"] = "Torch verification failed; model installation was not attempted."

required = ["main.py", "model_registry.py", "model_runtime_diagnostics.py", "foundation_models_research.py",
            "chronos2_research.py", "ttm_research.py", "ai_runtime_validation.py", "exness_api.py", "auto_paper.py"]
for name in required:
    exists = (APP / name).is_file()
    add_check("project_file:" + name, "passed" if exists else "failed", str(APP / name))

if "fatal" not in REPORT_DATA:
    # Baseline optional ML dependencies, then optuna (optional tuning).
    for req in ("requirements-ml.txt", "requirements-ml-foundation.txt", "requirements-ml-optuna.txt"):
        if (APP / req).is_file():
            ok, detail = pip_install(req)
            add_check("install:" + req, "passed" if ok else "skipped_or_failed", detail)

    # Actual scikit-learn training and prediction using the project's ML research code.
    try:
        from ml_research import run_ml_research
        ml = run_ml_research(synthetic_candles(520))
        learned = [x.get("model") for x in ml.get("models", []) if x.get("model_kind") == "learned"]
        if not learned: raise RuntimeError("No learned sklearn models were returned")
        add_check("sklearn_project_fit_predict", "passed", {"models": learned, "holdout_samples": ml.get("holdout_samples")})
    except Exception as exc:
        add_check("sklearn_project_fit_predict", "failed", f"{type(exc).__name__}: {exc}")

    # Install and explicitly run actual project adapters. Every model is isolated by a
    # requirements file and frozen constraints; dependency conflicts are reported, not forced.
    install_and_infer("chronos2", "requirements-ml-chronos2.txt", 1800)
    install_and_infer("granite_ttm", "requirements-ml-ttm.txt", 1800)
    install_and_infer("timesfm", "requirements-ml-timesfm.txt", 2500)
    install_and_infer("sundial", "requirements-ml-sundial.txt", 1800)
    install_and_infer("toto", "requirements-ml-toto.txt", 1200)

    # Kronos uses its upstream source repository, not a PyPI package named 'kronos'.
    kronos = {"id": "kronos", "inference_tested": False}
    source = Path(os.environ["TSL_RUNTIME_DIR"]) / "sources" / "Kronos"
    try:
        if not shutil.which("git"):
            raise RuntimeError("git is unavailable in this container; cannot fetch official Kronos source")
        source.parent.mkdir(parents=True, exist_ok=True)
        if not (source / "model.py").is_file():
            if source.exists(): shutil.rmtree(source)
            proc = subprocess.run(["git", "clone", "--depth", "1", "https://github.com/shiyu-coder/Kronos.git", str(source)],
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=900)
            if proc.returncode != 0: raise RuntimeError(proc.stdout[-1800:])
        req = source / "requirements.txt"
        if req.is_file():
            constraint = constraints_file()
            proc = subprocess.run(PIP + ["install", "--disable-pip-version-check", "--no-input", "--no-cache-dir",
                                         "--retries", "2", "--timeout", "45", "-c", str(constraint), "-r", str(req)],
                                  cwd=str(source), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=1800)
            if proc.returncode != 0: raise RuntimeError(proc.stdout[-2200:])
        os.environ["KRONOS_REPO_PATH"] = str(source)
        kronos.update(run_model("kronos")); kronos.update(status="passed", inference_tested=True)
    except Exception as exc:
        kronos.update(status="blocked_or_failed", reason=f"{type(exc).__name__}: {str(exc)[:1200]}")
    REPORT_DATA["models"].append(kronos)

    # These are deliberately not installed/downloaded without explicit license approval.
    REPORT_DATA["licenses_skipped"] = [
        {"id": "moirai", "status": "skipped_license_review", "reason": "The repository records the Moirai 2.0-R-small weights as CC-BY-NC-4.0 (non-commercial). No weights were downloaded."},
        {"id": "tirex", "status": "skipped_license_review", "reason": "NX-AI Community License requires a separate use-case/commercial-use review before installation and weight download."}
    ]

# Validate FastAPI routes and Exness integration without sending broker requests.
try:
    import main
    paths = set(main.app.openapi().get("paths", {}))
    expected = ["/health", "/research/ai-runtime-validation", "/research/chronos2-forecast",
                "/research/ttm-forecast", "/research/foundation-forecast", "/research/foundation-compare",
                "/exness/api/status", "/exness/api/test-connection"]
    missing = [p for p in expected if p not in paths]
    add_check("api_route_registration", "passed" if not missing else "failed", {"version": main.app.version, "missing": missing})
    add_check("exness_routes_present_read_only_check", "passed" if "/exness/api/status" in paths else "failed",
              "Route registration only; no credentials printed and no broker request sent.")
except Exception as exc:
    add_check("api_route_registration", "failed", f"{type(exc).__name__}: {exc}")

# Run the backend test suite only if pytest is already present in the application Python.
app_python = os.environ.get("TSL_APP_PYTHON", "python3")
try:
    probe = subprocess.run([app_python, "-c", "import pytest"], cwd=str(APP), stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=30)
    if probe.returncode == 0:
        tests = sorted(str(p) for p in APP.glob("test_*.py"))
        if tests:
            proc = subprocess.run([app_python, "-m", "pytest", "-q", *tests], cwd=str(APP),
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=1800)
            add_check("backend_pytest", "passed" if proc.returncode == 0 else "failed", proc.stdout[-9000:])
        else:
            add_check("backend_pytest", "skipped", "No test_*.py files found")
    else:
        add_check("backend_pytest", "skipped", "pytest is not installed in application Python; no global install attempted")
except Exception as exc:
    add_check("backend_pytest", "failed_or_timeout", f"{type(exc).__name__}: {exc}")

try:
    import torch
    REPORT_DATA["torch_after"] = torch.__version__
    add_check("torch_version_preserved", "passed" if torch.__version__ in {"2.5.1+cpu", "2.5.1"} else "failed", torch.__version__)
except Exception as exc:
    add_check("torch_version_preserved", "failed", str(exc))

passed = sum(x["status"] == "passed" for x in REPORT_DATA["checks"])
failed = sum(x["status"] in {"failed", "failed_or_timeout"} for x in REPORT_DATA["checks"])
model_passed = sum(x.get("status") == "passed" and x.get("inference_tested") for x in REPORT_DATA["models"])
model_failed = sum(str(x.get("status", "")).startswith(("failed", "blocked")) for x in REPORT_DATA["models"])
model_skipped = sum(str(x.get("status", "")).startswith("skipped") for x in REPORT_DATA["models"])
REPORT_DATA["summary"] = {
    "checks_passed": passed, "checks_failed": failed,
    "foundation_models_inference_passed": model_passed,
    "foundation_models_failed_or_blocked": model_failed,
    "foundation_models_skipped": model_skipped + len(REPORT_DATA["licenses_skipped"]),
    "live_trading_enabled": False,
    "overall_status": "completed_with_failures" if failed or model_failed else ("completed_with_skips" if model_skipped or REPORT_DATA["licenses_skipped"] else "completed")
}
REPORT.parent.mkdir(parents=True, exist_ok=True)
tmp = REPORT.with_suffix(".tmp")
tmp.write_text(json.dumps(REPORT_DATA, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
os.replace(tmp, REPORT)
print("\n========== TRADE SIGNAL LAB FINAL REPORT ==========")
print(json.dumps(REPORT_DATA["summary"], indent=2, ensure_ascii=False))
for row in REPORT_DATA["models"]:
    print(f"MODEL {row.get('id')}: {row.get('status')} | inference={row.get('inference_tested', False)}")
for row in REPORT_DATA["licenses_skipped"]:
    print(f"MODEL {row['id']}: {row['status']}")
print("REPORT_PATH=" + str(REPORT))
print("===================================================")
PY

log "Starting controlled installer and real adapter inference tests"
TSL_APP_PYTHON="$APP_PY" "$VPY" "$RUNTIME/tsl_one_shot_controller.py"

log "FINAL SCRIPT FINISHED"
log "REPORT=$REPORT"
log "LOG=$LOGFILE"
log "LIVE TRADING REMAINS DISABLED"
