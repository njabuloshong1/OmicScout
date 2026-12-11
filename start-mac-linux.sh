#!/usr/bin/env bash
# OmicScout - first run sets everything up, then opens the app.
set -e
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo "Creating a private Python environment..."
  python3 -m venv .venv
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -e ".[standard]"
  .venv/bin/python -m pip install "pywebview>=5" || echo "Window support not installed; using the browser instead."
fi
exec .venv/bin/python -m omicscout.desktop
