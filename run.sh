#!/usr/bin/env bash
# Scholia launcher (macOS / Linux). First run creates a virtual environment and installs dependencies.
set -euo pipefail
cd "$(dirname "$0")"
PY="${PYTHON:-python3}"
command -v "$PY" >/dev/null || { echo "Python 3.10+ is required (macOS: brew install python)"; exit 1; }
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)' || { echo "Python 3.10+ is required"; exit 1; }
if [ ! -d .venv ]; then
  echo "First run: creating virtual environment…"
  "$PY" -m venv .venv
  ./.venv/bin/pip install --upgrade pip -q
fi
if [ ! -f .venv/.deps-ok ] || [ requirements.txt -nt .venv/.deps-ok ]; then
  echo "Installing dependencies…"
  ./.venv/bin/pip install -q -r requirements.txt && touch .venv/.deps-ok
fi
exec ./.venv/bin/python -m scholia "$@"
