#!/usr/bin/env bash
# macOS: venv -> tests -> demo (MCP server as a subprocess over stdio) -> results/DEMO.md
#   bash scripts/run_all_mac.sh
set -euo pipefail
cd "$(dirname "$0")/.."
PY=$(command -v python3.12 || command -v python3.13 || command -v python3.11 || command -v python3)
[ -d .venv ] || "$PY" -m venv .venv
source .venv/bin/activate
pip install -q --upgrade pip
pip install -q -r requirements.txt
export PYTHONFAULTHANDLER=1 PYTHONPATH=.
echo "==> pytest"; python -m pytest -q
echo "==> demo"; python scripts/demo.py > /dev/null && echo "wrote results/DEMO.md"
echo "Done."
