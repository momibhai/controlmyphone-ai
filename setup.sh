#!/usr/bin/env bash
# ControlMyPhone AI - one-step setup for macOS / Linux
set -e
cd "$(dirname "$0")"
PY=$(command -v python3 || command -v python)
if [ -z "$PY" ]; then echo "Install Python 3.10+ first: https://www.python.org/downloads/"; exit 1; fi
[ -x .venv/bin/python ] || "$PY" -m venv .venv
.venv/bin/python -m pip install --upgrade pip >/dev/null
.venv/bin/python -m pip install -e .
echo "Opening the setup page in your browser (keep this terminal open)..."
.venv/bin/python -m controlmyphone setup
