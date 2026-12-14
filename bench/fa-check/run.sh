#!/bin/bash
# Flash-attention correctness check: WikiText-2 perplexity, FA off vs on (and production q8 KV).
# Needs the GPU memory: stops glm53 while running, restarts it at the end.
set -euo pipefail
cd "$(dirname "$0")"
ROOT=$(cd ../.. && pwd)
GLM_DIR=${GLM_DIR:-$(cat "$ROOT/install-dir" 2>/dev/null || echo "$ROOT")}
RUN_USER=${GLM_USER:-$(stat -c %U "$GLM_DIR")}
R=$GLM_DIR/runtime
M=$GLM_DIR/models/UD-IQ2_XXS/GLM-5.3-Flash-UD-IQ2_XXS-00001-of-00004.gguf
if [ ! -s wiki.test.raw ]; then
  echo "Provide the WikiText-2 raw test split as bench/fa-check/wiki.test.raw (see docs/benchmarks.md)." >&2
  exit 1
fi
head -c 250000 wiki.test.raw > wiki.slice.raw
sudo -A systemctl stop glm53
trap 'sudo -A systemctl start glm53' EXIT
[ $# -gt 0 ] || set -- "off f16" "on f16" "on q8_0"
for arm in "$@"; do
  read -r FA KV <<< "$arm"
  echo "=== fa=$FA kv=$KV $(date +%T)"
  sudo -A systemd-run --quiet --wait --pipe --uid="$RUN_USER" -p SupplementaryGroups="render video" \
    -p WorkingDirectory="$PWD" "$R/llama-perplexity" -m "$M" -f wiki.slice.raw \
    -c 8192 -b 2048 -ub 1024 -dev ROCm0 -ngl all --fit off --load-mode none \
    -fa "$FA" -ctk "$KV" -ctv "$KV" -t 8 > "ppl-fa$FA-$KV.log" 2>&1
  echo "exit=$? $(grep -E 'Final estimate' "ppl-fa$FA-$KV.log")"
done
sudo -A systemctl start glm53
trap - EXIT
echo "glm53 restarted $(date +%T)"
