#!/usr/bin/env bash
# Evaluate real local models with Ollama (https://ollama.com). Writes results/EVAL.md and the table in README.md.
#   bash scripts/eval_real_model.sh                    default models
#   bash scripts/eval_real_model.sh qwen3.5:4b         your choice
set -euo pipefail
cd "$(dirname "$0")/.."
command -v ollama >/dev/null || { echo "Install Ollama first: brew install ollama" >&2; exit 1; }
curl -sf http://localhost:11434/api/version >/dev/null || { (ollama serve >/tmp/ollama.log 2>&1 &); sleep 5; }
PY=$(command -v python3.12 || command -v python3.13 || command -v python3.11 || command -v python3)
[ -d .venv ] || "$PY" -m venv .venv
source .venv/bin/activate
pip install -q -r requirements.txt
[ $# -gt 0 ] || set -- qwen3.5:4b granite4:3b
python -m evals.run --rules
for m in "$@"; do
  ollama pull "$m"
  python -m evals.run --model "$m" --effort none
done
