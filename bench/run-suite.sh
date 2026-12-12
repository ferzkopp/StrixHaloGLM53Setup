#!/bin/bash
# Quality benchmark suite (Inspect Evals).
# Usage: run-suite.sh pilot|full [label ...]   or   run-suite.sh plan <plan-file> [label ...]
# Plan file lines: <label> <limit or 1-based range, e.g. 28-80> <minutes> [effort] [max_tokens]
# Environment (defaults: local GLM):
#   BENCH_MODEL  Inspect model spec, e.g. openai-api/glm/glm-5.3-flash
#   JUDGE_MODEL  grader / tau2 user simulator / writing critic (same spec format)
#   RUN_ID       log directory name under logs/ (default: <mode>-<timestamp>)
# Samples are a fixed seeded order (--sample-shuffle 42); a task stopped by its time
# budget keeps a prefix of that order, so compare models on the same sample IDs.
set -u
MODE=${1:-pilot}; shift || true
BENCH=$(cd "$(dirname "$0")" && pwd)
ROOT=$(dirname "$BENCH")
# Install directory recorded by setup.sh (api-key, server.env); defaults to the clone.
GLM_DIR=${GLM_DIR:-$(cat "$ROOT/install-dir" 2>/dev/null || echo "$ROOT")}
IE=$BENCH/inspect_evals
BENCH_MODEL=${BENCH_MODEL:-openai-api/glm/glm-5.3-flash}
JUDGE_MODEL=${JUDGE_MODEL:-$BENCH_MODEL}
RUN_ID=${RUN_ID:-$MODE-$(date +%Y%m%d-%H%M)}
# Parallel requests to the model under test (the local GLM server has one slot).
CONN=${BENCH_CONNECTIONS:-1}
LOGDIR=$BENCH/logs/$RUN_ID
mkdir -p "$LOGDIR"

# Inspect's HTTP client otherwise aborts (and retries) any request after 600 s;
# max-effort answers at ~20 tok/s can take over an hour.
export INSPECT_HTTP_REQUEST_TIMEOUT=${INSPECT_HTTP_REQUEST_TIMEOUT:-6000}
# llama-server directly (8001 behind the gateway), so the benchmark's own effort applies
# and its traffic stays out of the chat archive.
GLM_PORT=$(sed -n 's/^GLM_PORT=//p' "$GLM_DIR/server.env" 2>/dev/null)
export GLM_BASE_URL=${GLM_BASE_URL:-http://127.0.0.1:${GLM_PORT:-8000}/v1}
export GLM_API_KEY=${GLM_API_KEY:-$(cat "$GLM_DIR/api-key")}
[ -f "$BENCH/judge.env" ] && set -a && . "$BENCH/judge.env" && set +a

# Copilot judge: start the localhost adapter for this run if it is not already up.
if [[ "$JUDGE_MODEL" == openai-api/cpj/* ]] && \
   [ "$(curl -s -o /dev/null -w '%{http_code}' "$CPJ_BASE_URL/models")" != 200 ]; then
  (cd "$BENCH/copilot-judge" && exec .venv/bin/python server.py >> server.log 2>&1) &
  JUDGE_PID=$!
  trap 'kill $JUDGE_PID 2>/dev/null' EXIT
  for _ in $(seq 1 24); do
    [ "$(curl -s -o /dev/null -w '%{http_code}' "$CPJ_BASE_URL/models")" = 200 ] && break
    sleep 5
  done
  echo "copilot judge adapter pid=$JUDGE_PID status=$(curl -s -o /dev/null -w '%{http_code}' "$CPJ_BASE_URL/models")"
fi

# label:task:pilot-limit:full-limit:full-minutes   (run in this order; GPQA last)
TASKS=(
  ifeval:ifeval:5:120:45
  bfcl_single:bfcl:5:150:25
  bfcl_multi:bfcl:2:10:30
  simpleqa_verified:simpleqa_verified:5:200:35
  tau2_retail:tau2_retail:2:8:50
  writingbench:writingbench:3:30:60
  humaneval:humaneval:5:80:90
  gpqa_diamond:gpqa_diamond:5:198:135
)
WB_DOMAINS='["Meeting Summary","Technical Documentation","Engineering Report","Test Report","Financial Reports","Sales Report","Work Report","Educational Report","Internship Report"]'
BFCL_SINGLE='[exec_multiple,exec_parallel,exec_parallel_multiple,exec_simple,irrelevance,multiple,parallel,parallel_multiple,simple_java,simple_javascript,simple_python,sql,live_irrelevance,live_multiple,live_parallel,live_parallel_multiple,live_relevance,live_simple]'
task_args() {
  ARGS=()
  # Z.ai: reasoning_effort=max (model default) for benchmark reproduction; high elsewhere to fit 8 h.
  EFFORT=high; MAXTOK=16384
  case $1 in
    gpqa_diamond|humaneval|bigcodebench) EFFORT=max; MAXTOK=65536 ;;
  esac
  case $1 in
    bfcl_single) ARGS=(-T "categories=$BFCL_SINGLE") ;;
    bfcl_multi) ARGS=(-T "categories=[multi_turn_base]") ;;
    tau2_retail) ARGS=(--model-role "user=$JUDGE_MODEL" -T message_limit=60) ;;
    # Original paper grader (plain-text A/B/C); the default tool-call grader needs tool support.
    simpleqa_verified) ARGS=(--model-role "grader=$JUDGE_MODEL" -T scorer=original) ;;
    writingbench) ARGS=(-T "judge_model=$JUDGE_MODEL" -T "domain2=$WB_DOMAINS") ;;
  esac
}
task_name() { local s l t; for s in "${TASKS[@]}"; do IFS=: read -r l t _ <<< "$s"; [ "$l" = "$1" ] && echo "$t"; done; }
ENTRIES=()
if [ "$MODE" = plan ]; then
  PLAN=$1; shift
  while read -r label limit minutes effort maxtok; do
    [[ -z "$label" || "$label" == \#* ]] && continue
    ENTRIES+=("$label:$limit:$minutes:${effort:-}:${maxtok:-}")
  done < "$PLAN"
else
  for spec in "${TASKS[@]}"; do
    IFS=: read -r label task pilot full minutes <<< "$spec"
    if [ "$MODE" = full ]; then ENTRIES+=("$label:$full:$minutes::"); else ENTRIES+=("$label:$pilot:120::"); fi
  done
fi
[ $# -gt 0 ] && SELECT=" $* " || SELECT=""

# Wait (up to 45 min) for the local server when it is the model under test.
if [[ "$BENCH_MODEL" == openai-api/glm/* ]]; then
  for _ in $(seq 1 270); do
    [ "$(curl -s -o /dev/null -w '%{http_code}' "${GLM_BASE_URL%/v1}/health")" = 200 ] && break
    sleep 10
  done
fi

{
echo "run=$RUN_ID mode=$MODE model=$BENCH_MODEL judge=$JUDGE_MODEL connections=$CONN start=$(date -Is)"
echo "inspect_evals=$(git -C "$IE" rev-parse --short HEAD) inspect_ai=$("$IE/.venv/bin/inspect" --version)"
echo "server.env: $(tr '\n' ' ' < "$GLM_DIR/server.env" 2>/dev/null)"
} | tee "$LOGDIR/run-info.txt"

for entry in "${ENTRIES[@]}"; do
  IFS=: read -r label limit minutes effort maxtok <<< "$entry"
  [ -n "$SELECT" ] && [[ "$SELECT" != *" $label "* ]] && continue
  task=$(task_name "$label")
  [ -z "$task" ] && { echo "=== unknown label $label, skipped"; continue; }
  budget=$((minutes * 60))
  task_args "$label"
  [ -n "$effort" ] && EFFORT=$effort
  [ -n "$maxtok" ] && MAXTOK=$maxtok
  echo "=== $label limit=$limit effort=$EFFORT max_tokens=$MAXTOK budget=${budget}s $(date -Is)"
  # SIGINT lets Inspect cancel cleanly and keep completed samples (resume: inspect eval-retry).
  (cd "$IE" && timeout -s INT -k 120 "$budget" .venv/bin/inspect eval "inspect_evals/$task" \
      --model "$BENCH_MODEL" "${ARGS[@]}" \
      --limit "$limit" --epochs 1 --sample-shuffle 42 --seed 42 \
      --reasoning-effort "$EFFORT" --max-tokens "$MAXTOK" \
      --max-connections "$CONN" --max-samples "$CONN" --max-sandboxes "$((CONN + 1))" \
      --timeout 6000 --no-fail-on-error \
      --log-dir "$LOGDIR" --display plain) 2>&1 | tail -25
  echo "=== $label exit=${PIPESTATUS[0]} $(date -Is)"
done
# A task stopped by its time budget may be killed before Inspect finalizes its log;
# rebuild such logs from the sample buffer (no-op error for finished logs).
for f in "$LOGDIR"/*.eval; do
  "$IE/.venv/bin/inspect" log recover "$f" --overwrite >/dev/null 2>&1 && echo "recovered $(basename "$f")"
done
"$IE/.venv/bin/python" "$BENCH/summarize.py" "$LOGDIR" | tee "$LOGDIR/summary.md"
echo "done $(date -Is)"
