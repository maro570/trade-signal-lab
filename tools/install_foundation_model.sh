#!/usr/bin/env bash
set -euo pipefail
MODEL="${1:-}"
case "$MODEL" in kronos|timesfm|tirex|moirai|sundial|toto) ;; *) echo "Usage: $0 {kronos|timesfm|tirex|moirai|sundial|toto}" >&2; exit 2;; esac
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="$ROOT/.venvs/foundation-$MODEL"
PYTHON_BIN="${PYTHON_BIN:-python3}"
"$PYTHON_BIN" -m venv "$VENV"
"$VENV/bin/python" -m pip install --upgrade pip setuptools wheel
"$VENV/bin/python" -m pip install -r "$ROOT/backend/requirements-ml-foundation.txt"
if [[ "$MODEL" == "kronos" ]]; then
  REPO="$ROOT/.venvs/kronos-repo"
  if [[ ! -d "$REPO/.git" ]]; then git clone --depth 1 https://github.com/shiyu-coder/Kronos.git "$REPO"; fi
  if [[ -f "$REPO/requirements.txt" ]]; then "$VENV/bin/python" -m pip install -r "$REPO/requirements.txt"; fi
  echo "Kronos repo ready. Set: export KRONOS_REPO_PATH='$REPO'"
else
  "$VENV/bin/python" -m pip install -r "$ROOT/backend/requirements-ml-$MODEL.txt"
fi
cat <<EOF
\nEnvironment created: $VENV
Activate it with:
  source "$VENV/bin/activate"
Then start the backend from the project root. Model checkpoints are fetched lazily only when the selected forecast endpoint is explicitly called.
EOF
