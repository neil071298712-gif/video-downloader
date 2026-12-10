#!/bin/bash
set -e
cd "$(dirname "$0")"
if [ -f .env ]; then set -a; . ./.env; set +a; fi
HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8000}"
# 優先用專案 venv，否則用系統 python
if [ -x ../.venv/bin/uvicorn ]; then
  exec ../.venv/bin/uvicorn app.main:app --host "$HOST" --port "$PORT"
else
  exec uvicorn app.main:app --host "$HOST" --port "$PORT"
fi
