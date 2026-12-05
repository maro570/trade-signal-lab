#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="/app/data/tsl-ml-runtime/local-ai"
PIDFILE="$ROOT/candidate-server.pid"
[ -s "$PIDFILE" ] || { echo "No candidate PID file; nothing to stop."; exit 0; }
PID="$(cat "$PIDFILE")"
case "$PID" in *[!0-9]*|'') echo "Invalid candidate PID file; refusing to kill."; exit 1;; esac
CMD="/proc/$PID/cmdline"
if [ -r "$CMD" ] && tr '\0' ' ' < "$CMD" | grep -q 'llama-server'; then
  kill "$PID"
  echo "Stop signal sent to candidate llama-server PID $PID."
  rm -f "$PIDFILE"
else
  echo "Recorded process is not llama-server; refusing to kill it." >&2
  exit 1
fi
