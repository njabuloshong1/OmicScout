#!/usr/bin/env bash
# Spatial Data Agent - first run sets everything up, then opens the browser interface.
set -e
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo "Creating a private Python environment..."
  python3 -m venv .venv
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -e ".[standard]"
fi
exec .venv/bin/sda serve
