#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
if [ ! -f .env ]; then cp .env.example .env; fi
printf '%s\n' "Edit backend/.env and set APP_CONFIG_TOKEN before using in-app AI key setup."
uvicorn main:app --host 127.0.0.1 --port 8000
