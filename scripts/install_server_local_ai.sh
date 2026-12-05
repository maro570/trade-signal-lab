#!/usr/bin/env bash
set -Eeuo pipefail

# Stage 1: install CPU-only llama.cpp + one small GGUF model on the durable server volume.
# This script does NOT start the model or enable AI automatically.
ROOT="/app/data/tsl-ml-runtime/local-ai"
MODEL_DIR="/app/data/models"
MODEL="$MODEL_DIR/LFM2.5-350M-Q4_K_M.gguf"
RELEASE="b12921"
ARCHIVE="llama-${RELEASE}-bin-ubuntu-x64.tar.gz"
ARCHIVE_URL="https://github.com/ggml-org/llama.cpp/releases/download/${RELEASE}/${ARCHIVE}"
MODEL_URL="https://huggingface.co/LiquidAI/LFM2.5-350M-GGUF/resolve/main/LFM2.5-350M-Q4_K_M.gguf"
MODEL_SHA256="7e6f72643caafc9a68256686638c4d7916f2cec76d1df478d4c3ddcd95a6aed4"
MIN_FREE_MB=900

fail(){ echo "ERROR: $*" >&2; exit 1; }
download(){
  python3 - "$1" "$2" <<'PY'
import shutil, sys, time, urllib.request
url, destination = sys.argv[1:3]
last_error = None
for attempt in range(3):
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "TradeSignalLab-Installer/1.0"})
        with urllib.request.urlopen(request, timeout=90) as response, open(destination, "wb") as output:
            shutil.copyfileobj(response, output, length=1024 * 1024)
            output.flush()
        break
    except Exception as exc:
        last_error = exc
        try:
            open(destination, "wb").close()
        except OSError:
            pass
        if attempt < 2:
            time.sleep(2 ** attempt)
else:
    raise SystemExit(f"Download failed after 3 attempts: {type(last_error).__name__}: {last_error}")
PY
}
command -v tar >/dev/null 2>&1 || fail "tar is required"
command -v sha256sum >/dev/null 2>&1 || fail "sha256sum is required"
command -v python3 >/dev/null 2>&1 || fail "python3 is required"
[ "$(uname -s)" = "Linux" ] || fail "Linux server required"
[ "$(uname -m)" = "x86_64" ] || fail "This pinned CPU archive is x86_64; no unsupported binary will be installed"
[ -d /app/data ] || fail "/app/data durable mount is missing"
mkdir -p "$ROOT/bin" "$ROOT/runtime" "$ROOT/tmp" "$MODEL_DIR"
FREE_MB="$(df -Pm /app/data | awk 'NR==2 {print $4}')"
[ "${FREE_MB:-0}" -ge "$MIN_FREE_MB" ] || fail "Need at least ${MIN_FREE_MB} MB free on /app/data; found ${FREE_MB:-unknown} MB"

# Avoid competing with the 8 forecasting engines or consuming their memory budget.
python3 - <<'PY'
from pathlib import Path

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
    raise SystemExit("STOP: cgroup v1/v2 memory readings unavailable or unlimited; candidate preparation stopped.")
available, version = snapshot
required = 900 * 1024 * 1024
if available < required:
    raise SystemExit(f"STOP: only {available // (1024*1024)} MiB headroom ({version}); need 900 MiB. Pause engine inference and optimizer jobs.")
print(f"Memory admission passed: {available // (1024*1024)} MiB headroom ({version}).")
PY

if ! find "$ROOT/runtime" -type f -name llama-server -perm -u+x -print -quit | grep -q .; then
  download "$ARCHIVE_URL" "$ROOT/tmp/$ARCHIVE"
  mkdir -p "$ROOT/tmp/llama-extract"
  tar -xzf "$ROOT/tmp/$ARCHIVE" -C "$ROOT/tmp/llama-extract"
  SERVER="$(find "$ROOT/tmp/llama-extract" -type f -name llama-server -print -quit)"
  [ -n "$SERVER" ] || fail "llama-server not found in official release archive"
  # Keep the release's complete directory layout and shared libraries intact.
  cp -a "$ROOT/tmp/llama-extract/." "$ROOT/runtime/"
  rm -rf "$ROOT/tmp/llama-extract" "$ROOT/tmp/$ARCHIVE"
fi

if [ ! -s "$MODEL" ]; then
  download "$MODEL_URL" "$ROOT/tmp/model.gguf.part"
  printf '%s  %s\n' "$MODEL_SHA256" "$ROOT/tmp/model.gguf.part" | sha256sum -c -
  mv "$ROOT/tmp/model.gguf.part" "$MODEL"
else
  printf '%s  %s\n' "$MODEL_SHA256" "$MODEL" | sha256sum -c -
fi

cat > "$ROOT/start-local-ai.sh" <<'START'
#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="/app/data/tsl-ml-runtime/local-ai"
MODEL="/app/data/models/LFM2.5-350M-Q4_K_M.gguf"
SERVER="$(find "$ROOT/runtime" -type f -name llama-server -perm -u+x -print -quit)"
[ -n "$SERVER" ] && [ -x "$SERVER" ] || { echo "llama-server binary missing"; exit 1; }
[ -s "$MODEL" ] || { echo "GGUF model missing"; exit 1; }
PIDFILE="$ROOT/llama-server.pid"
if [ -s "$PIDFILE" ]; then
  OLD_PID="$(cat "$PIDFILE")"
  if [[ "$OLD_PID" =~ ^[0-9]+$ ]] && [ -r "/proc/$OLD_PID/cmdline" ] && tr '\0' ' ' < "/proc/$OLD_PID/cmdline" | grep -q 'llama-server'; then
    echo "llama-server is already running as PID $OLD_PID"
    exit 0
  fi
  rm -f "$PIDFILE"
fi
python3 - <<'PY'
from pathlib import Path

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
    raise SystemExit("STOP: cgroup v1/v2 memory readings unavailable or unlimited; local inference start refused.")
available, version = snapshot
required = 900 * 1024 * 1024
if available < required:
    raise SystemExit(f"STOP: only {available // (1024*1024)} MiB headroom ({version}); need 900 MiB. Pause engine inference and optimizer jobs.")
print(f"Memory admission passed: {available // (1024*1024)} MiB headroom ({version}).")
PY
# One request at a time; small context and CPU-only execution.
nohup "$SERVER" --model "$MODEL" --alias tsl-local --host 127.0.0.1 --port 8088 \
  --ctx-size 1024 --parallel 1 --threads 2 --batch-size 64 --ubatch-size 32 \
  --n-gpu-layers 0 --jinja --no-webui > "$ROOT/llama-server.log" 2>&1 &
echo $! > "$ROOT/llama-server.pid"
echo "Started loopback-only llama.cpp server. Check /health and $ROOT/llama-server.log."
START
chmod 0755 "$ROOT/start-local-ai.sh"

cat > "$ROOT/stop-local-ai.sh" <<'STOP'
#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="/app/data/tsl-ml-runtime/local-ai"
PIDFILE="$ROOT/llama-server.pid"
[ -s "$PIDFILE" ] || { echo "No PID file; nothing to stop."; exit 0; }
PID="$(cat "$PIDFILE")"
case "$PID" in *[!0-9]*|'') echo "Invalid PID file"; exit 1;; esac
if [ -r "/proc/$PID/cmdline" ] && tr '\0' ' ' < "/proc/$PID/cmdline" | grep -q 'llama-server'; then
  kill "$PID"
  echo "Stop signal sent to llama-server PID $PID"
else
  echo "Recorded process is not llama-server; refusing to kill it."
fi
rm -f "$PIDFILE"
STOP
chmod 0755 "$ROOT/stop-local-ai.sh"

echo "STAGED_OK"
echo "Binary: $(find "$ROOT/runtime" -type f -name llama-server -print -quit)"
echo "Model: $MODEL"
echo "Start only after stopping heavy engine jobs: $ROOT/start-local-ai.sh"
echo "Stop: $ROOT/stop-local-ai.sh"
echo
echo "After reviewing the staged files, add these non-secret variables in the Blitz app environment:"
echo "TSL_LOCAL_AI_ENABLED=true"
echo "TSL_LOCAL_AI_BASE_URL=http://127.0.0.1:8088"
echo "TSL_LOCAL_AI_MODEL_PATH=$MODEL"
echo "TSL_LOCAL_AI_MODEL_ALIAS=tsl-local"
echo
echo "Then start llama.cpp only while engine inference jobs are paused."
echo "Verify GET http://127.0.0.1:8088/health from the server."
echo "Verify the authenticated app endpoint GET /ai/local/status before using the AI screen."
echo "This installer did not start inference or enable the backend feature."
