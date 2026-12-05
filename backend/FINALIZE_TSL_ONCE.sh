#!/usr/bin/env bash
# One-time, bounded, read-only Trade Signal Lab activation.
set -Eeuo pipefail
umask 077

APP=/app
if [[ -s "$APP/main.py" ]]; then
  BACKEND="$APP"
elif [[ -s "$APP/backend/main.py" ]]; then
  BACKEND="$APP/backend"
else
  echo "FATAL: backend main.py not found under /app or /app/backend"
  exit 2
fi
DATA="$APP/data"
REPORT_DIR="$DATA/tsl-ml-runtime/finalization"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$REPORT_DIR"
REPORT="$REPORT_DIR/activation-$STAMP.log"
exec > >(tee -a "$REPORT") 2>&1

echo "=== TRADE SIGNAL LAB ONE-TIME ACTIVATION ==="
echo "UTC=$STAMP"
echo "Backend=$BACKEND"
echo "Read-only only: no orders, no settings/weights/risk changes."
for f in main.py ai_supervisor.py local_ai_runtime.py demo_history_sync.py demo_order_history_sync.py real_history_sync.py real_order_history_sync.py; do
  [[ -s "$BACKEND/$f" ]] || { echo "FATAL: missing $BACKEND/$f"; exit 2; }
done
echo "[OK] Backend and isolated Demo/Real history modules found."

if [[ -r /sys/fs/cgroup/memory.max && -r /sys/fs/cgroup/memory.current ]]; then
  MAX=$(cat /sys/fs/cgroup/memory.max); CUR=$(cat /sys/fs/cgroup/memory.current)
  if [[ "$MAX" =~ ^[0-9]+$ && "$CUR" =~ ^[0-9]+$ ]]; then
    FREE=$((MAX-CUR)); echo "Memory headroom bytes=$FREE"
    if (( FREE < 250000000 )); then echo "STOP: low memory headroom; no sync attempted."; exit 3; fi
  fi
fi

echo "--- Compile backend ---"
python3 -m compileall -q "$BACKEND"
echo "[OK] compileall passed."

echo "--- Preserve existing local AI ---"
MODEL="$DATA/models/LFM2.5-350M-Q4_K_M.gguf"
LLAMA="$DATA/tsl-ml-runtime/local-ai/runtime-b12921/llama-b12921/llama-server"
[[ -s "$MODEL" ]] && echo "[OK] Existing local model found." || echo "[WARN] Existing local model not found at expected path."
[[ -x "$LLAMA" ]] && echo "[OK] Existing llama.cpp found." || echo "[WARN] Existing llama.cpp not found at expected path."
if command -v curl >/dev/null 2>&1 && curl -fsS --max-time 4 http://127.0.0.1:8088/health >/dev/null 2>&1; then echo "[OK] Local AI health responds."; else echo "[WARN] Local AI is not responding; no reinstall/download attempted."; fi

echo "--- Profile status and one bounded history sync ---"
cd "$BACKEND"
PYTHONPATH="$BACKEND" timeout 420 python3 - <<'PY'
import json
import main
try:
    profiles = main.exness_profile_status()
    print("EXNESS_PROFILES", json.dumps(profiles, sort_keys=True))
except Exception as exc:
    print("EXNESS_PROFILES", json.dumps({"status":"unavailable","error_type":type(exc).__name__}))
for mode, fn in (("demo", main._sync_demo_learning_history), ("real", main._sync_real_learning_history)):
    try:
        result = fn()
        print("HISTORY_SYNC", json.dumps({
            "account_mode": mode, "status": result.get("status","unknown"),
            "pages_read": result.get("pages_read",0),
            "items_scanned": result.get("items_scanned",0),
            "outcomes_imported": result.get("outcomes_imported",0),
            "outcomes_skipped": result.get("outcomes_skipped",0),
            "execution": result.get("execution","read_only")
        }, sort_keys=True))
    except Exception as exc:
        print("HISTORY_SYNC", json.dumps({"account_mode":mode,"status":"failed","error_type":type(exc).__name__},sort_keys=True))
print("SAFETY", json.dumps({
    "demo_real_ledgers_separate": True,
    "real_history_used_as_demo_evidence": False,
    "net_pnl_learning_enabled": False,
    "orders_sent": False, "settings_changed": False,
    "weights_changed": False, "live_trading_enabled": False,
    "note": "Net-PnL learning stays disabled until broker costs, currency conversion and order-position allocation are verified."
}, sort_keys=True))
PY
RC=$?
echo "REPORT=$REPORT"
echo "SYNC_EXIT=$RC"
exit "$RC"
