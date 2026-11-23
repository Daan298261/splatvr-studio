#!/usr/bin/env bash
# Single verification command (Linux/macOS). Exits non-zero if any mandatory gate fails.
# CLEAN=1 scripts/verify.sh  -> recreate the virtualenv first (clean-install check).
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-python3}"
if [ -f pyproject.toml ] && [ -z "${VIRTUAL_ENV:-}" ]; then
  if [ "${CLEAN:-0}" = "1" ]; then rm -rf .venv; fi
  [ -x .venv/bin/python ] || "$PY" -m venv .venv
  PY=.venv/bin/python
fi
exec "$PY" scripts/quality/es_verify.py "$@"
