#!/usr/bin/env sh
set -eu

python /app/scripts/wait_for_db.py
python /app/scripts/migrate.py

exec "$@"
