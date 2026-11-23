@echo off
setlocal
cd /d %~dp0
py -m venv .venv
call .venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
if not exist .env copy .env.example .env
echo Edit backend\.env and set APP_CONFIG_TOKEN before using in-app AI key setup.
uvicorn main:app --host 127.0.0.1 --port 8000
