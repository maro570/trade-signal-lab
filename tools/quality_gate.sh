#!/usr/bin/env bash
# Repeatable local release gate for Trade Signal Lab.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

printf '\n[1/4] Python syntax checks\n'
python -m compileall -q backend

printf '\n[2/4] Backend test suite\n'
python -m pytest -q backend --disable-warnings --maxfail=1

printf '\n[3/4] Trading safety defaults\n'
python - <<'PY'
from pathlib import Path
p = Path('backend/.env.example').read_text(encoding='utf-8')
required = {
    'LIVE_TRADING_DEMO_ENABLED': 'false',
    'LIVE_TRADING_REAL_ENABLED': 'false',
    'LIVE_AUTO_REAL_ENABLED': 'false',
}
for key, expected in required.items():
    matches = [line.split('=', 1)[1].strip().lower() for line in p.splitlines()
               if line.strip().startswith(key + '=')]
    if not matches or matches[-1] != expected:
        raise SystemExit(f'FAIL: {key} must default to {expected}')
print('PASS: Demo and Real execution gates default to false')
PY

printf '\n[4/4] Android build-tool availability\n'
if [[ -x android/gradlew ]]; then
  (cd android && ./gradlew :app:assembleDebug)
elif command -v gradle >/dev/null 2>&1; then
  (cd android && gradle :app:assembleDebug)
else
  echo 'NOT RUN: Gradle wrapper and system Gradle are unavailable; Android APK was not built.'
fi
