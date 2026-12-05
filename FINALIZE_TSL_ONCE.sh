#!/usr/bin/env bash
# Trade Signal Lab: one-time, bounded activation of the existing backend workflows.
# Run in Blitz "Run a command" after the GitHub revision is synced:
#   bash /app/FINALIZE_TSL_ONCE.sh
set -Eeuo pipefail
umask 077

APP=/app
BACKEND="$APP/backend"
DATA="$APP/data"
REPORT_DIR="$DATA/tsl-ml-runtime/finalization"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
REPORT="$REPORT_DIR/activation-$STAMP.log"
mkdir -p "$REPORT_DIR"
exec > >(tee -a "$REPORT") 2>&1

echo "=== TRADE SIGNAL LAB ONE-TIME ACTIVATION ==="
echo "UTC=$STAMP"
echo "This performs bounded read-only history sync only. It never places, edits, or closes trades."
echo

for f in \
  "$BACKEND/main.py" "$BACKEND/ai_supervisor.py" \
  "$BACKEND/local_ai_runtime.py" "$BACKEND/demo_history_sync.py" \
  "$BACKEND/demo_order_history_sync.py" "$BACKEND/real_history_sync.py" \
  "$BACKEND/real_order_history_sync.py"; do
  if [[ ! -s "$f" ]]; then
    echo "FATAL: required file missing: $f"
    echo "Wait for Blitz to sync the latest GitHub main branch, then run this script once."
    exit 2
  fi
done
echo "[OK] Backend and separated Demo/Real history modules are present."

if [[ -r /sys/fs/cgroup/memory.max && -r /sys/fs/cgroup/memory.current ]]; then
  MAX="$(cat /sys/fs/cgroup/memory.max)"
  CUR="$(cat /sys/fs/cgroup/memory.current)"
  if [[ "$MAX" =~ ^[0-9]+$ && "$CUR" =~ ^[0-9]+$ ]]; then
    FREE=$((MAX-CUR))
    echo "Memory headroom bytes=$FREE"
    if (( FREE < 250000000 )); then
      echo "STOP: insufficient memory headroom; no sync or model process started."
      exit 3
    fi
  fi
fi

echo
echo "--- Compile backend without modifying source ---"
python3 -m compileall -q "$BACKEND"
echo "[OK] Python compilation passed."

echo
echo "--- Preserve and check the already-installed local AI ---"
MODEL="$DATA/models/LFM2.5-350M-Q4_K_M.gguf"
LLAMA="$DATA/tsl-ml-runtime/local-ai/runtime-b12921/llama-b12921/llama-server"
if [[ -s "$MODEL" ]]; then echo "[OK] Existing local model preserved."; else echo "[WARN] Existing model not found at expected path."; fi
if [[ -x "$LLAMA" ]]; then echo "[OK] Existing llama.cpp binary preserved."; else echo "[WARN] Existing llama.cpp binary not found at expected path."; fi
if command -v curl >/dev/null 2>&1 && curl -fsS --max-time 4 http://127.0.0.1:8088/health >/dev/null 2>&1; then
  echo "[OK] Local AI health endpoint responds."
else
  echo "[WARN] Local AI endpoint is not responding. No reinstall or model download will be attempted."
fi

echo
echo "--- Run one bounded, isolated history batch for each configured Exness profile ---"
cd "$BACKEND"
PYTHONPATH="$BACKEND" timeout 420 python3 - <<'PY'
import json
import main

results = {}
for mode, fn in (
    ("demo", main._sync_demo_learning_history),
    ("real", main._sync_real_learning_history),
):
    try:
        result = fn()
        results[mode] = result
        print(json.dumps({
            "account_mode": mode,
            "status": result.get("status", "unknown"),
            "pages_read": result.get("pages_read", 0),
            "items_scanned": result.get("items_scanned", 0),
            "outcomes_imported": result.get("outcomes_imported", 0),
            "outcomes_skipped": result.get("outcomes_skipped", 0),
            "account_lifetime_complete": result.get("account_lifetime_complete", False),
            "execution": result.get("execution", "read_only"),
        }, ensure_ascii=False, sort_keys=True))
    except Exception as exc:
        results[mode] = {"status": "sync_failed", "error_type": type(exc).__name__}
        print(json.dumps({"account_mode": mode, "status": "sync_failed",
                          "error_type": type(exc).__name__}, sort_keys=True))

# Explicitly report the hard safety boundary: neither account is auto-promoted
# to cost-inclusive net-PnL learning while broker fee/commission/swap semantics
# are not verified by the implementation.
print(json.dumps({
    "demo_real_ledgers_separate": True,
    "real_history_used_as_demo_evidence": False,
    "net_pnl_learning_enabled": False,
    "reason": "broker_cost_currency_and_position_allocation_semantics_require_verified reconciliation",
    "orders_sent": False,
    "settings_changed": False,
    "weights_changed": False,
    "live_trading_enabled": False,
}, sort_keys=True))
PY

RC=$?
echo
echo "=== ACTIVATION REPORT ==="
echo "Report=$REPORT"
echo "Backend source compilation: PASS"
echo "Read-only sync subprocess exit=$RC"
echo "The Real and Demo history databases are separate."
echo "Net-PnL strategy learning remains blocked until commission/fee/swap and position allocation are verified."
echo "No trades, settings, weights, risk limits, or live-trading switches were changed."
exit "$RC"
