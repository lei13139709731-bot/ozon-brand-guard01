#!/usr/bin/env sh
set -eu

.venv/bin/ruff check .
.venv/bin/mypy app
.venv/bin/pytest
