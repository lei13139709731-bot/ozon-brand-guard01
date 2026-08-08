#!/usr/bin/env sh
set -eu

if [ ! -x .venv/bin/python ]; then
    python3.12 -m venv .venv
    .venv/bin/python -m pip install -e ".[dev]"
fi

.venv/bin/alembic upgrade head
exec .venv/bin/uvicorn app.main:app --reload
