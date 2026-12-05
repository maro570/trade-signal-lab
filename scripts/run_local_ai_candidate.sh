#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

# Start exactly one staged candidate on loopback :8089. Never replaces :8088.
ROOT="/app/data/tsl-ml-runtime/local-ai"
MODEL_ROOT="/app/data/models/candidates"
RUNTIME_ROOT="/app/data/tsl-ml-runtime/local-ai/runtime-b12921"
PIDFILE="$ROOT/candidate-server.pid"
LOG="$ROOT/candidate-server.log"
CANDIDATE="${1:-}"

case "$CANDIDATE" in
  qwen35_0_8b_q4km)
    MODEL="$MODEL_ROOT/qwen35_0_8b_q4km/Qwen3.5-0.8B-Q4_K_M.gguf"
    ;;
  qwen3_0_6b_q4km)
    MODEL="$MODEL_ROOT/qwen3_0_6b_q4km/Qwen3-0.6B-Q4_K_M.gguf"
    ;;
  *)
    echo "Usage: $0 qwen35_0_8b_q4km|qwen3_0_6b_q4km" >&2
    exit 2
    ;;
esac

fail(){ echo "STOP: $*" >&2; exit 1; }
[ -s "$MODEL" ] || fail "Candidate model is missing: $MODEL"
SERVER="$(find "$RUNTIME_ROOT" -type f -name llama-server -perm -u+x -print -quit)"
[ -n "$SERVER" ] && [ -x "$SERVER" ] || fail "Pinned llama.cpp b12921 server binary is missing."
[ ! -s "$PIDFILE" ] || fail "Candidate PID file exists; run scripts/stop_local_ai_candidate.sh first."

# Never start beside the active 8088 model or another llama.cpp server.
for proc in /proc/[0-9]*/cmdline; do
  [ -r "$proc" ] || continue
  cmd="$(tr '\0' ' ' < "$proc" 2>/dev/null || true)"
  case "$cmd" in
    *llama-server*)
      fail "Another llama-server is already running. Stop it and pause engine inference before A/B testing."
      ;;
  esac
done

python3 - <<'PY'
from pathlib import Path
import socket

candidates = (
    (Path("/sys/fs/cgroup/memory.max"), Path("/sys/fs/cgroup/memory.current"), "v2"),
    (Path("/sys/fs/cgroup/memory/memory.limit_in_bytes"),
     Path("/sys/fs/cgroup/memory/memory.usage_in_bytes"), "v1"),
)
snapshot = None
for limit_path, usage_path, version in candidates:
    try:
        if not limit_path.is_file() or not usage_path.is_file():
            continue
        raw = limit_path.read_text().strip()
        if raw == "max":
            continue
        limit = int(raw)
        if limit >= (1 << 60):
            continue
        snapshot = (limit - int(usage_path.read_text().strip()), version)
        break
    except (OSError, ValueError):
        continue
if snapshot is None:
    raise SystemExit("STOP: cgroup v1/v2 memory readings unavailable; candidate not started.")
available, version = snapshot
required = 900 * 1024 * 1024
if available < required:
    raise SystemExit(f"STOP: only {available // (1024*1024)} MiB headroom ({version}); need 900 MiB.")
with socket.socket() as sock:
    if sock.connect_ex(("127.0.0.1", 8089)) == 0:
        raise SystemExit("STOP: port 8089 is already occupied.")
print(f"Candidate memory admission passed: {available // (1024*1024)} MiB ({version}).")
PY

nohup "$SERVER" --model "$MODEL" --alias tsl-candidate \
  --host 127.0.0.1 --port 8089 --ctx-size 1024 --parallel 1 \
  --threads 2 --batch-size 32 --ubatch-size 16 \
  --n-gpu-layers 0 --jinja --no-webui > "$LOG" 2>&1 < /dev/null &
PID=$!
echo "$PID" > "$PIDFILE"
sleep 2
if ! kill -0 "$PID" 2>/dev/null; then
  rm -f "$PIDFILE"
  fail "Candidate server exited. Inspect $LOG."
fi
echo "CANDIDATE_STARTED: $CANDIDATE"
echo "Endpoint: http://127.0.0.1:8089"
echo "Health: GET http://127.0.0.1:8089/health"
echo "Log: $LOG"
echo "No application environment variable or active model path was changed."
