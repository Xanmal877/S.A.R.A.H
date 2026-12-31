#!/bin/bash
# A simulated month of the daemon (#110): bash scripts/soak.sh [--days N] [--seed S]
cd "$(dirname "$0")/.." || exit 1
PY=python3
[ -x .venv/bin/python ] && PY=.venv/bin/python
exec env PYTHONDONTWRITEBYTECODE=1 timeout 900 "${SOAK_PYTHON:-$PY}" -B -m tests.soak "$@"
