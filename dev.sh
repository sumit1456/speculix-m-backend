#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
python=.venv/bin/python
if [[ -f .env ]]; then
  exec "$python" -m dotenv -f .env run --no-override -- "$python" -m uvicorn app.main:app --reload
fi
exec "$python" -m uvicorn app.main:app --reload
