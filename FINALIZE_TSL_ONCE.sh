#!/usr/bin/env bash
# Trade Signal Lab - one-run safe finalization / verification
# Run from Blitz "Run a command": bash /app/FINALIZE_TSL_ONCE.sh
set -Eeuo pipefail
umask 077

APP_ROOT="/app"
DATA_ROOT="/app/data"
REPORT_DIR="$DATA_ROOT/tsl-ml-runtime/finalization"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
REPORT="$REPORT_DIR/finalization-$STAMP.txt"
LOCAL_AI_DIR="$DATA_ROOT/tsl-ml-runtime/local-ai"
LOCAL_AI_START="$LOCAL_AI_DIR/start-local-ai.sh"
LOCAL_AI_URL="http://127.0.0.1:8088/health"

mkdir -p "$REPORT_DIR"
exec > >(tee -a "$REPORT") 2>&1

failures=0
warn() { printf '[WARN] %s\n' "$*"; }
ok() { printf '[OK] %s\n' "$*"; }
fail() { printf '[FAIL] %s\n' "$*"; failures=$((failures+1)); }

echo "=== TRADE SIGNAL LAB SAFE FINALIZATION ==="
echo "UTC: $STAMP"
echo "App: $APP_ROOT"
echo "Data: $DATA_ROOT"
echo "This script preserves existing models/data and never sends broker orders."
echo

[[ -d "$APP_ROOT" ]] && ok "App root exists" || { fail "Missing /app"; exit 1; }
[[ -d "$DATA_ROOT" ]] && ok "Durable data root exists" || { fail "Missing /app/data"; exit 1; }
command -v python3 >/dev/null 2>&1 && ok "python3 available" || { fail "python3 unavailable"; exit 1; }

echo
echo "--- Preserve and verify existing local AI ---"
MODEL="$DATA_ROOT/models/LFM2.5-350M-Q4_K_M.gguf"
SERVER="$LOCAL_AI_DIR/runtime-b12921/llama-b12921/llama-server"
[[ -s "$MODEL" ]] && ok "Existing local model retained" || warn "Expected local model not found at $MODEL"
[[ -x "$SERVER" ]] && ok "Existing llama.cpp server binary retained" || warn "Existing llama-server binary not found at expected path"
if curl -fsS --max-time 4 "$LOCAL_AI_URL" >/dev/null 2>&1; then
  ok "Local AI health endpoint responds"
else
  warn "Local AI is not responding; script will not start/reinstall it automatically"
fi

echo
echo "--- Resource guard ---"
if [[ -r /sys/fs/cgroup/memory.max && -r /sys/fs/cgroup/memory.current ]]; then
  max="$(cat /sys/fs/cgroup/memory.max)"
  cur="$(cat /sys/fs/cgroup/memory.current)"
  if [[ "$max" =~ ^[0-9]+$ && "$cur" =~ ^[0-9]+$ ]]; then
    free=$((max-cur))
    printf 'Memory limit: %s bytes; current use: %s bytes; headroom: %s bytes\n' "$max" "$cur" "$free"
    (( free > 400000000 )) && ok "Memory headroom above conservative verification floor" || warn "Low memory headroom; no model/process will be started"
  else
    warn "Container memory limit is not numeric"
  fi
else
  warn "cgroup memory metrics unavailable"
fi

echo
echo "--- Required project components ---"
for f in \
  "$APP_ROOT/backend/main.py" \
  "$APP_ROOT/backend/ai_supervisor.py" \
  "$APP_ROOT/backend/local_ai_runtime.py" \
  "$APP_ROOT/backend/demo_history_sync.py" \
  "$APP_ROOT/backend/demo_order_history_sync.py" \
  "$APP_ROOT/backend/strategy_config_store.py" \
  "$APP_ROOT/backend/engine_config_store.py"; do
  if [[ -s "$f" ]]; then ok "Found ${f#/app/}"; else fail "Missing ${f#/app/}"; fi
done

echo
echo "--- Compile Python sources (no source edits) ---"
if python3 -m compileall -q "$APP_ROOT/backend"; then ok "Backend Python compilation passed"; else fail "Backend Python compilation failed"; fi

echo
echo "--- Run available backend tests ---"
if python3 -m pytest --version >/dev/null 2>&1; then
  if [[ -d "$APP_ROOT/backend" ]]; then
    if (cd "$APP_ROOT" && python3 -m pytest -q backend); then ok "Backend pytest suite passed"; else fail "Backend pytest suite failed"; fi
  fi
else
  warn "pytest is not installed; test suite skipped (no packages installed by this script)"
fi

echo
echo "--- Verify account-learning boundaries ---"
python3 - <<'PY'
import os, pathlib, re
root=pathlib.Path("/app/backend")
files=list(root.glob("*.py")) if root.exists() else []
text="\n".join(p.read_text(errors="ignore") for p in files)
checks={
 "Demo history sync module": (root/"demo_history_sync.py").exists(),
 "Real history sync module": (root/"real_history_sync.py").exists(),
 "Local AI runtime module": (root/"local_ai_runtime.py").exists(),
 "Strategy config store": (root/"strategy_config_store.py").exists(),
 "Engine config store": (root/"engine_config_store.py").exists(),
}
for name,passed in checks.items():
 print(("[OK] " if passed else "[NOT VERIFIED] ")+name)
# This is deliberately an audit only: never infer Real-learning support from Demo code.
if not checks["Real history sync module"]:
 print("[BLOCKED] Separate Real account history ingestion is not present as a dedicated backend module.")
print("[INFO] Script does not enable live trading, modify risk limits, apply strategy weights, or expose broker credentials.")
PY

echo
echo "--- Runtime safety state ---"
python3 - <<'PY'
import os
for key in ("LIVE_TRADING_ENABLED","TSL_LIVE_TRADING_ENABLED","EXNESS_LIVE_TRADING_ENABLED"):
 value=os.getenv(key)
 print(f"{key}={value if value is not None else 'unset'}")
print("No environment variables were changed.")
PY

echo
echo "=== FINAL RESULT ==="
if (( failures == 0 )); then
  echo "VERIFICATION_FINISHED_WITHOUT_BLOCKING_ERRORS"
else
  echo "VERIFICATION_FINISHED_WITH $failures BLOCKING ERROR(S)"
fi
echo "Report: $REPORT"
echo "NOTE: Passing this script does not prove live Exness Demo/Real workflows, push notifications, or deployment correctness."
exit "$(( failures > 0 ? 1 : 0 ))"
