#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"

if [ ! -d ".venv" ]; then
  echo "[1/2] Creating .venv..."
  python3 -m venv .venv
fi

if [ ! -f ".venv/.deps_installed" ]; then
  echo "[2/2] Installing dependencies..."
  .venv/bin/python -m pip install --upgrade pip >/dev/null
  .venv/bin/python -m pip install -r requirements.txt
  touch .venv/.deps_installed
fi

exec .venv/bin/python -m streamlit run app.py
