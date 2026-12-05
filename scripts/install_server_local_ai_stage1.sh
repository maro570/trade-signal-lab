#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

# Trade Signal Lab - Local AI stage 1.
# Downloads a pinned CPU llama.cpp release and a checksum-verified GGUF model.
# Does NOT start inference, change app environment variables, or touch engine data.

DATA="/app/data"
ROOT="$DATA/tsl-ml-runtime/local-ai"
MODEL_DIR="$DATA/models"
MODEL="$MODEL_DIR/LFM2.5-350M-Q4_K_M.gguf"
RELEASE="b12921"
ARCHIVE="llama-${RELEASE}-bin-ubuntu-x64.tar.gz"
ARCHIVE_URL="https://github.com/ggml-org/llama.cpp/releases/download/${RELEASE}/${ARCHIVE}"
MODEL_URL="https://huggingface.co/LiquidAI/LFM2.5-350M-GGUF/resolve/main/LFM2.5-350M-Q4_K_M.gguf"
MODEL_SHA256="7e6f72643caafc9a68256686638c4d7916f2cec76d1df478d4c3ddcd95a6aed4"
RUNTIME="$ROOT/runtime-${RELEASE}"
TMP="$ROOT/tmp"
MIN_DISK_MB=900

fail() { echo "ERROR: $*" >&2; exit 1; }

download() {
  python3 -c 'import sys,urllib.request,shutil; src,dst=sys.argv[1:3]; req=urllib.request.Request(src,headers={"User-Agent":"TradeSignalLab-Installer/1.0"}); r=urllib.request.urlopen(req,timeout=60); f=open(dst,"wb"); shutil.copyfileobj(r,f); f.close(); r.close()' "$1" "$2"
}

[ "$(uname -s)" = "Linux" ] || fail "Linux is required."
[ "$(uname -m)" = "x86_64" ] || fail "This pinned release requires x86_64."
[ -d "$DATA" ] || fail "$DATA durable storage is unavailable."

for cmd in tar sha256sum python3 df awk find grep cp chmod tr flock; do
  command -v "$cmd" >/dev/null 2>&1 || fail "Required command missing: $cmd"
done

mkdir -p "$ROOT" "$TMP" "$MODEL_DIR"
exec 9>"$ROOT/install.lock"
/usr/bin/flock -n 9 || fail "Another Local AI installation is running."

FREE_MB="$(df -Pm "$DATA" | awk 'NR==2 {print $4}')"
[[ "$FREE_MB" =~ ^[0-9]+$ ]] || fail "Cannot determine free disk space."
[ "$FREE_MB" -ge "$MIN_DISK_MB" ] || fail "Need at least ${MIN_DISK_MB}MB free; found ${FREE_MB}MB."

echo "[1/4] Checking durable storage and disk: ${FREE_MB}MB free."

SERVER=""
if [ -x "$RUNTIME/bin/llama-server" ]; then
  SERVER="$RUNTIME/bin/llama-server"
else
  echo "[2/4] Downloading llama.cpp ${RELEASE} CPU release."
  ARCHIVE_TMP="$TMP/$ARCHIVE.part"
  EXTRACT="$TMP/extract-${RELEASE}"
  rm -f "$ARCHIVE_TMP"
  rm -rf "$EXTRACT"
  mkdir -p "$EXTRACT"

  download "$ARCHIVE_URL" "$ARCHIVE_TMP"
  tar -xzf "$ARCHIVE_TMP" -C "$EXTRACT"

  FOUND="$(find "$EXTRACT" -type f -name llama-server -print -quit || true)"
  [ -n "$FOUND" ] || fail "llama-server not found in the downloaded archive."

  mkdir -p "$RUNTIME"
  cp -a "$EXTRACT/." "$RUNTIME/"
  SERVER="$(find "$RUNTIME" -type f -name llama-server -print -quit || true)"
  [ -n "$SERVER" ] || fail "Could not stage llama-server."
  chmod 0755 "$SERVER"
  rm -rf "$EXTRACT" "$ARCHIVE_TMP"
fi

[ -x "$SERVER" ] || fail "llama-server is not executable."
"$SERVER" --version >/dev/null 2>&1 || fail "llama-server cannot execute on this host."
echo "Binary staged: $SERVER"

echo "[3/4] Checking/downloading model."
if [ -e "$MODEL" ]; then
  [ -s "$MODEL" ] || fail "Model path exists but is empty; refusing to overwrite it."
  printf '%s  %s\n' "$MODEL_SHA256" "$MODEL" | sha256sum -c - || fail "Existing model checksum failed; original was not changed."
else
  MODEL_TMP="$TMP/model.gguf.part"
  rm -f "$MODEL_TMP"
  download "$MODEL_URL" "$MODEL_TMP"
  printf '%s  %s\n' "$MODEL_SHA256" "$MODEL_TMP" | sha256sum -c - || fail "Downloaded model checksum failed."
  mv "$MODEL_TMP" "$MODEL"
fi

cat > "$ROOT/start-local-ai.sh" <<'START'
#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
ROOT="/app/data/tsl-ml-runtime/local-ai"
MODEL="/app/data/models/LFM2.5-350M-Q4_K_M.gguf"
SERVER="$(find "$ROOT/runtime-b12921" -type f -name llama-server -print -quit)"
PIDFILE="$ROOT/llama-server.pid"
LOG="$ROOT/llama-server.log"
fail(){ echo "ERROR: $*" >&2; exit 1; }

[ -x "$SERVER" ] || fail "llama-server binary missing."
[ -s "$MODEL" ] || fail "GGUF model missing."

if [ -s "$PIDFILE" ]; then
  OLD="$(cat "$PIDFILE")"
  if [[ "$OLD" =~ ^[0-9]+$ ]] && [ -r "/proc/$OLD/cmdline" ] && tr '\0' ' ' < "/proc/$OLD/cmdline" | grep -q 'llama-server'; then
    echo "Already running: PID $OLD"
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
        usage = int(usage_path.read_text().strip())
        if raw == "max":
            continue
        limit = int(raw)
        if limit >= (1 << 60):
            continue
        snapshot = (limit - usage, version)
        break
    except (OSError, ValueError):
        continue

if snapshot is None:
    raise SystemExit("STOP: cgroup v1/v2 memory readings unavailable or unlimited; inference not started.")
available, version = snapshot
required = 900 * 1024 * 1024
if available < required:
    raise SystemExit(
        f"STOP: only {available // (1024*1024)} MiB headroom (cgroup {version}); "
        f"need {required // (1024*1024)} MiB. Pause engine inference jobs and retry."
    )
print(f"Memory admission passed: {available // (1024*1024)} MiB headroom (cgroup {version}).")
PY

nohup "$SERVER" --model "$MODEL" --alias tsl-local \
  --host 127.0.0.1 --port 8088 --ctx-size 1024 --parallel 1 \
  --threads 2 --batch-size 64 --ubatch-size 32 \
  --n-gpu-layers 0 --jinja --no-webui > "$LOG" 2>&1 < /dev/null &
PID=$!
echo "$PID" > "$PIDFILE"
sleep 2
if ! kill -0 "$PID" 2>/dev/null; then
  rm -f "$PIDFILE"
  echo "Startup failed; inspect $LOG" >&2
  exit 1
fi
echo "Started on loopback only. PID=$PID; log=$LOG"
echo "Check health locally: curl --fail http://127.0.0.1:8088/health"
START

cat > "$ROOT/stop-local-ai.sh" <<'STOP'
#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="/app/data/tsl-ml-runtime/local-ai"
PIDFILE="$ROOT/llama-server.pid"
[ -s "$PIDFILE" ] || { echo "Local AI is not recorded as running."; exit 0; }
PID="$(cat "$PIDFILE")"
case "$PID" in *[!0-9]*|'') echo "Invalid PID file; refusing to kill."; exit 1;; esac
if [ -r "/proc/$PID/cmdline" ] && tr '\0' ' ' < "/proc/$PID/cmdline" | grep -q 'llama-server'; then
  kill "$PID"
  echo "Stop signal sent to llama-server PID $PID."
else
  echo "PID is not llama-server; refusing to kill it." >&2
  exit 1
fi
rm -f "$PIDFILE"
STOP

chmod 0755 "$ROOT/start-local-ai.sh" "$ROOT/stop-local-ai.sh"

echo "[4/4] STAGED_OK"
echo "Binary: $SERVER"
echo "Model: $MODEL"
echo "Start command (NOT run): $ROOT/start-local-ai.sh"
echo "Stop command: $ROOT/stop-local-ai.sh"
echo "No inference process was started."
echo "No Blitz environment variables or trading settings were changed."
echo "No existing engine weights, reports, or journals were modified."
