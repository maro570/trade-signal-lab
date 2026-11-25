#!/usr/bin/env bash
# TSL_ENGINES_FINAL_SAFE.sh
# Safe, resumable, sequential engine installer and inference auditor.
# Runs on Blitz only. Never sends broker orders.

set -Eeuo pipefail
umask 077

APP_ROOT="${TSL_APP_ROOT:-/app}"
BACKEND="$APP_ROOT/backend"
DATA_ROOT="/app/data/tsl-ml-runtime"
BASE_VENV="$DATA_ROOT/venv"
ENV_ROOT="$DATA_ROOT/model-envs"
STATE_ROOT="$DATA_ROOT/engine-state"
LOG_ROOT="$DATA_ROOT/engine-logs"
REPORT="$STATE_ROOT/final-report.txt"
LOCK="$STATE_ROOT/engines.lock"

mkdir -p "$ENV_ROOT" "$STATE_ROOT" "$LOG_ROOT"

exec 9>"$LOCK"
if ! flock -n 9; then
  echo "Another engine setup process is already running. Exiting safely."
  exit 20
fi

log(){ printf '[%s] %s\n' "$(date -u +%FT%TZ)" "$*" | tee -a "$REPORT"; }
have(){ command -v "$1" >/dev/null 2>&1; }

if [[ ! -d "$BACKEND" || ! -f "$BACKEND/main.py" ]]; then
  echo "ERROR: backend/main.py not found. Expected project root: $APP_ROOT"
  exit 2
fi

if [[ ! -x "$BASE_VENV/bin/python" ]]; then
  echo "ERROR: Persistent base Python environment not found: $BASE_VENV"
  exit 3
fi

PY="$BASE_VENV/bin/python"
TORCH_VERSION="$("$PY" -c 'import torch; print(torch.__version__)' 2>/dev/null || true)"
if [[ "$TORCH_VERSION" != "2.5.1+cpu" ]]; then
  echo "ERROR: Expected existing PyTorch 2.5.1+cpu; found: ${TORCH_VERSION:-missing}"
  echo "No attempt will be made to replace or upgrade PyTorch."
  exit 4
fi

# Preserve existing Hugging Face cache location and contents.
export HF_HOME="${HF_HOME:-/app/data/huggingface}"
export HUGGINGFACE_HUB_CACHE="${HUGGINGFACE_HUB_CACHE:-$HF_HOME/hub}"
export TRANSFORMERS_CACHE="${TRANSFORMERS_CACHE:-$HF_HOME}"
export HF_HUB_DISABLE_TELEMETRY=1
export TOKENIZERS_PARALLELISM=false
export OMP_NUM_THREADS=1
export MKL_NUM_THREADS=1
export OPENBLAS_NUM_THREADS=1
export PYTHONUNBUFFERED=1
export TSL_FOUNDATION_DEVICE=cpu
export CHRONOS2_DEVICE=cpu
export TTM_DEVICE=cpu

mkdir -p "$HF_HOME"

free_bytes(){ df -PB1 "$DATA_ROOT" | awk 'NR==2{print $4}'; }
memory_limit_mb(){
  if [[ -r /sys/fs/cgroup/memory.max ]]; then
    v=$(cat /sys/fs/cgroup/memory.max)
    [[ "$v" =~ ^[0-9]+$ ]] && echo $((v/1024/1024)) && return
  fi
  echo 0
}
memory_current_mb(){
  if [[ -r /sys/fs/cgroup/memory.current ]]; then
    v=$(cat /sys/fs/cgroup/memory.current)
    [[ "$v" =~ ^[0-9]+$ ]] && echo $((v/1024/1024)) && return
  fi
  echo 0
}
available_mb(){
  awk '/MemAvailable:/ {print int($2/1024)}' /proc/meminfo 2>/dev/null || echo 0
}

# Persist state atomically. Existing successful results are not repeated.
set_state(){
  local id="$1" status="$2" detail="$3"
  printf '%s\t%s\t%s\t%s\n' "$id" "$status" "$(date -u +%FT%TZ)" "$detail" \
    > "$STATE_ROOT/$id.state.tmp"
  mv "$STATE_ROOT/$id.state.tmp" "$STATE_ROOT/$id.state"
}
get_state(){
  [[ -f "$STATE_ROOT/$1.state" ]] && cut -f2 "$STATE_ROOT/$1.state" || true
}

# Never use a global pip install. Each engine gets an isolated environment
# that can see the already-installed base Torch without modifying it.
make_env(){
  local id="$1" env="$ENV_ROOT/$1"
  if [[ ! -x "$env/bin/python" ]]; then
    "$PY" -m venv --system-site-packages "$env"
  fi
  echo "$env"
}

install_req(){
  local id="$1" req="$2" env="$ENV_ROOT/$1"
  [[ -f "$req" ]] || { echo "Missing requirements file: $req"; return 1; }
  "$env/bin/python" -m pip install --disable-pip-version-check --no-input \
    --upgrade-strategy only-if-needed -r "$req"
  "$env/bin/python" -c 'import torch; assert torch.__version__=="2.5.1+cpu", torch.__version__'
}

# Test actual adapter inference using synthetic candles.
# This verifies the model can load and produce finite forecast values;
# it does NOT prove predictive accuracy or profitability.
run_probe(){
  local id="$1" env="$ENV_ROOT/$1" logfile="$LOG_ROOT/$1-inference.log"
  local adapter="$2"
  cat > "$STATE_ROOT/probe_$id.py" <<'PY'
import os, sys, math, json
sys.path.insert(0, os.environ["TSL_BACKEND"])
from types import SimpleNamespace

n = 512
candles = []
price = 1.1000
for i in range(n):
    close = price + (0.00001 * math.sin(i/7.0)) + (0.000002 * (i % 5))
    op = price
    hi = max(op, close) + 0.00003
    lo = min(op, close) - 0.00003
    candles.append(SimpleNamespace(
        open=op, high=hi, low=lo, close=close,
        volume=100.0, timestamp=1700000000+i*60
    ))
    price = close

name = os.environ["TSL_ADAPTER"]
if name == "chronos2":
    from chronos2_research import run_chronos2_forecast
    result = run_chronos2_forecast(candles, "1m", 3)
elif name == "ttm":
    from ttm_research import run_ttm_forecast
    result = run_ttm_forecast(candles, "1m", 3)
else:
    from foundation_models_research import run_foundation_forecast
    result = run_foundation_forecast(name, candles, "1m", 3)

rows = result.get("forecast")
if not isinstance(rows, list) or len(rows) != 3:
    raise RuntimeError("Forecast output is missing or incomplete")
def values(row):
    if "forecast_close" in row:
        return [row["forecast_close"]]
    return [row[k] for k in ("q10","median","q90") if k in row]
for row in rows:
    vals = values(row)
    if not vals or any(not math.isfinite(float(v)) for v in vals):
        raise RuntimeError("Forecast contains invalid numeric values")
print(json.dumps({
    "model": name, "inference": "PASS",
    "forecast_steps": len(rows),
    "checkpoint": result.get("checkpoint", result.get("model")),
    "execution": result.get("execution", "research_only"),
    "broker_orders_sent": False
}))
PY
  export TSL_BACKEND="$BACKEND" TSL_ADAPTER="$adapter"
  timeout 900 "$env/bin/python" "$STATE_ROOT/probe_$id.py" \
    >"$logfile" 2>&1
}

: > "$REPORT"
log "TRADE SIGNAL LAB ENGINE RESTORE"
log "Project: $APP_ROOT"
log "Torch preserved: $TORCH_VERSION"
log "HF cache: $HF_HOME"
log "Disk free bytes: $(free_bytes)"
log "Cgroup memory limit MB: $(memory_limit_mb)"
log "Cgroup memory current MB: $(memory_current_mb)"
log "System available memory MB: $(available_mb)"
log "Execution mode: sequential; CPU; no broker orders"

# Avoid starting heavy work when the container is already under pressure.
LIMIT="$(memory_limit_mb)"
CURRENT="$(memory_current_mb)"
if [[ "$LIMIT" -gt 0 && "$CURRENT" -gt 0 && $((LIMIT-CURRENT)) -lt 350 ]]; then
  log "STOP: less than 350 MB cgroup memory headroom. No model installation or inference started."
  exit 10
fi

# Each entry: ID | requirements file | adapter name | minimum RAM headroom MB
# License-restricted models remain blocked pending explicit approval.
declare -a IDS=(
  "chronos2"
  "ttm"
  "kronos"
  "timesfm"
  "tirex"
  "moirai"
  "sundial"
  "toto"
)

declare -A REQS=(
  [chronos2]="$BACKEND/requirements-ml-chronos2.txt"
  [ttm]="$BACKEND/requirements-ml-ttm.txt"
  [kronos]=""
  [timesfm]="$BACKEND/requirements-ml-timesfm.txt"
  [tirex]="$BACKEND/requirements-ml-tirex.txt"
  [moirai]="$BACKEND/requirements-ml-moirai.txt"
  [sundial]="$BACKEND/requirements-ml-sundial.txt"
  [toto]="$BACKEND/requirements-ml-toto.txt"
)

declare -A ADAPTERS=(
  [chronos2]="chronos2"
  [ttm]="ttm"
  [kronos]="kronos"
  [timesfm]="timesfm"
  [tirex]="tirex"
  [moirai]="moirai"
  [sundial]="sundial"
  [toto]="toto"
)

# Conservative guardrails for this small-memory container.
# Values are minimum free headroom before attempting a model.
declare -A NEED=(
  [chronos2]=650
  [ttm]=500
  [kronos]=500
  [timesfm]=1800
  [tirex]=900
  [moirai]=1100
  [sundial]=900
  [toto]=650
)

for id in "${IDS[@]}"; do
  old="$(get_state "$id")"
  if [[ "$old" == "INFERENCE_PASS" ]]; then
    log "$id: previously passed inference; preserving result and skipping."
    continue
  fi

  case "$id" in
    tirex)
      set_state "$id" "BLOCKED_LICENSE_REVIEW" "NX-AI Community License requires review"
      log "$id: skipped; license review and approval required."
      continue
      ;;
    moirai)
      set_state "$id" "BLOCKED_LICENSE_REVIEW" "CC-BY-NC-4.0 non-commercial weights"
      log "$id: skipped; non-commercial license requires explicit clearance."
      continue
      ;;
    kronos)
      # Adapter imports upstream package `model`; its requirements file is
      # intentionally not a pip package. Do not clone over an existing repo.
      KRONOS_DIR="$DATA_ROOT/upstream/Kronos"
      if [[ ! -f "$KRONOS_DIR/model/__init__.py" ]]; then
        set_state "$id" "BLOCKED_UPSTREAM_SOURCE" "Official upstream source not present; no destructive clone attempted"
        log "$id: upstream source missing/incomplete; deferred safely."
        continue
      fi
      set_state "$id" "BLOCKED_UPSTREAM_SOURCE" "Needs reviewed upstream dependency installation and tokenizer/checkpoint validation"
      log "$id: source exists but requires separate dependency audit; not blindly installed."
      continue
      ;;
  esac

  if [[ "$(free_bytes)" -lt 1500000000 ]]; then
    set_state "$id" "SKIPPED_LOW_DISK" "Less than 1.5 GB free disk"
    log "$id: skipped; disk headroom below 1.5 GB."
    continue
  fi

  need="${NEED[$id]}"
  avail="$(available_mb)"
  if [[ "$LIMIT" -gt 0 && "$CURRENT" -gt 0 ]]; then
    headroom=$((LIMIT-CURRENT))
  else
    headroom="$avail"
  fi
  if [[ "$headroom" -lt "$need" ]]; then
    set_state "$id" "SKIPPED_LOW_MEMORY" "Available headroom ${headroom}MB; threshold ${need}MB"
    log "$id: skipped due to memory guard (${headroom}MB headroom)."
    continue
  fi

  env="$(make_env "$id")"
  if [[ ! -f "${REQS[$id]}" ]]; then
    set_state "$id" "FAILED_REQUIREMENTS_MISSING" "${REQS[$id]}"
    log "$id: requirements file missing."
    continue
  fi

  if [[ "$old" != "DEPENDENCIES_INSTALLED" ]]; then
    log "$id: installing optional dependencies in isolated environment."
    if install_req "$id" "${REQS[$id]}" >"$LOG_ROOT/$id-install.log" 2>&1; then
      set_state "$id" "DEPENDENCIES_INSTALLED" "Isolated environment ready"
    else
      set_state "$id" "FAILED_INSTALL" "See $LOG_ROOT/$id-install.log"
      log "$id: dependency installation failed; see per-engine log."
      continue
    fi
  fi

  # Refresh memory measurement immediately before inference.
  CURRENT="$(memory_current_mb)"
  if [[ "$LIMIT" -gt 0 && "$CURRENT" -gt 0 && $((LIMIT-CURRENT)) -lt "$need" ]]; then
    set_state "$id" "SKIPPED_LOW_MEMORY" "Memory headroom fell below threshold before inference"
    log "$id: memory guard prevented inference."
    continue
  fi

  log "$id: starting real adapter inference (synthetic test candles)."
  if run_probe "$id" "${ADAPTERS[$id]}" ; then
    set_state "$id" "INFERENCE_PASS" "Real adapter loaded and returned validated forecast"
    log "$id: INFERENCE PASS."
  else
    set_state "$id" "FAILED_INFERENCE" "See $LOG_ROOT/$id-inference.log"
    log "$id: inference failed; see per-engine log."
  fi

  # Allow process memory to return before the next engine.
  sleep 5
done

# Verify baseline modules and API route registration without sending requests
# to Exness and without executing paper/live orders.
log "Checking baseline research and API imports."
if "$PY" -c 'import sys; sys.path.insert(0,"'"$BACKEND"'"); import main, auto_paper; print("API_IMPORT_PASS", main.app.version); print("PAPER_IMPORT_PASS", auto_paper.status().get("execution"))' \
  >"$LOG_ROOT/backend-check.log" 2>&1; then
  log "Backend import check passed."
else
  log "Backend import check failed; see backend-check.log."
fi

log "FINAL ENGINE STATES:"
for id in "${IDS[@]}"; do
  state="$(get_state "$id")"
  [[ -n "$state" ]] || state="NOT_RUN"
  log "$id = $state"
done

log "Reports: $REPORT"
log "Logs: $LOG_ROOT"
log "State: $STATE_ROOT"
log "No live trading or broker order was performed."
log "A passing synthetic inference test is not evidence of forecast accuracy or profitability."
echo
echo "ENGINE RESTORE FINISHED"
echo "Read report: $REPORT"
