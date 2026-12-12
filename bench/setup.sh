#!/bin/bash
# Recreate the benchmark environments that are not stored in git:
#   bench/inspect_evals (Inspect Evals at a pinned commit, with its venv)
#   bench/copilot-judge/.venv (Copilot SDK judge adapter)
# Do not run while a benchmark is in progress: `uv sync` rewrites the venv.
set -eu
BENCH=$(cd "$(dirname "$0")" && pwd)
INSPECT_EVALS_COMMIT=b4353165b10f40f71aa9b1dbb029cecb0e01389f

UV=$(command -v uv || echo "$HOME/.local/bin/uv")
if [ ! -x "$UV" ]; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi

[ -d "$BENCH/inspect_evals" ] || \
  git clone https://github.com/UKGovernmentBEIS/inspect_evals.git "$BENCH/inspect_evals"
git -C "$BENCH/inspect_evals" checkout -q "$INSPECT_EVALS_COMMIT"
(cd "$BENCH/inspect_evals" &&
  "$UV" sync --python 3.13 --extra ifeval --group ifeval --extra bfcl &&
  "$UV" pip install openai==3.66.0)   # needed by Inspect's openai-api provider

(cd "$BENCH/copilot-judge" &&
  "$UV" venv -q --python 3.13 .venv &&
  "$UV" pip install -q --python .venv/bin/python microsoft-copilot-sdk==2.0.11 aiohttp==3.14.5 &&
  .venv/bin/python -m copilot download-runtime --in-process)

# Docker is needed for HumanEval/BigCodeBench sandboxes:
#   sudo apt-get install docker.io docker-compose-v2 && sudo usermod -aG docker "$USER"
echo "Benchmark environments ready. Judge: create bench/judge.env from judge.env.example"
echo "and bench/copilot-judge/github-token (fine-grained PAT, Copilot Requests, mode 600)."
