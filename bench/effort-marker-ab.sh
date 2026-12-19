#!/bin/bash
# A/B benchmark of GLM_EFFORT_MARKER (docs/benchmarks.md#effort-marker-validation): runs
# plans/effort-marker.txt with the marker at the start, then after the last user message,
# restarting glm53 in between, and finally restores the original server.env value.
# Usage: ./bench/effort-marker-ab.sh     starts transient unit glm53-effort-ab (about 17 h)
# Follow: journalctl -u glm53-effort-ab -f
# Results: bench/logs/marker-start-<stamp>/summary.md and bench/logs/marker-turn-<stamp>/summary.md
set -eu
BENCH=$(cd "$(dirname "$0")" && pwd)
ROOT=$(dirname "$BENCH")
GLM_DIR=$(cat "$ROOT/install-dir" 2>/dev/null || echo "$ROOT")
RUN_USER=${GLM_USER:-$(stat -c %U "$BENCH")}
UNIT=glm53-effort-ab

if [ "${1:-}" != --run ]; then
  [ "$(systemctl show "$UNIT" -p LoadState --value)" = not-found ] || sudo -A systemctl reset-failed "$UNIT"
  # Root, because switching the template restarts glm53; the suite itself runs as RUN_USER.
  sudo -A systemd-run --unit="$UNIT" -p Nice=5 --setenv=GLM_USER="$RUN_USER" \
    --setenv=STAMP="$(date +%Y%m%d-%H%M)" /bin/bash "$BENCH/effort-marker-ab.sh" --run
  echo "Started. Follow with: journalctl -u $UNIT -f"
  exit 0
fi

ENV_FILE=$GLM_DIR/server.env
RUN_HOME=$(getent passwd "$RUN_USER" | cut -d: -f6)
PORT=$(sed -n 's/^GLM_PORT=//p' "$ENV_FILE"); PORT=${PORT:-8001}
ORIGINAL=$(sed -n 's/^GLM_EFFORT_MARKER=//p' "$ENV_FILE"); ORIGINAL=${ORIGINAL:-start}

serving() {
  curl -s -H "Authorization: Bearer $(cat "$GLM_DIR/api-key")" "http://127.0.0.1:$PORT/props" |
    grep -q 'glm53-effort-marker: turn' && echo turn || echo start
}

set_marker() {
  # As the owner, so server.env keeps its ownership.
  if grep -q '^GLM_EFFORT_MARKER=' "$ENV_FILE"; then
    runuser -u "$RUN_USER" -- sed -i "s/^GLM_EFFORT_MARKER=.*/GLM_EFFORT_MARKER=$1/" "$ENV_FILE"
  else
    runuser -u "$RUN_USER" -- sh -c "echo GLM_EFFORT_MARKER=$1 >> '$ENV_FILE'"
  fi
  [ "$(serving)" != "$1" ] || return 0
  echo "=== restarting glm53 with GLM_EFFORT_MARKER=$1 $(date -Is)"
  systemctl reset-failed glm53 2>/dev/null || true
  systemctl restart glm53
  for _ in $(seq 1 120); do
    [ "$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/health")" = 200 ] && break
    sleep 5
  done
  [ "$(serving)" = "$1" ] || { echo "glm53 does not serve the $1 template" >&2; return 1; }
}

trap 'set_marker "$ORIGINAL" || true; echo "=== restored GLM_EFFORT_MARKER=$ORIGINAL $(date -Is)"' EXIT
cd "$BENCH"
for marker in start turn; do
  set_marker "$marker"
  echo "=== $marker run $(date -Is)"
  runuser -u "$RUN_USER" -- env HOME="$RUN_HOME" RUN_ID="marker-$marker-$STAMP" \
    /bin/bash "$BENCH/run-suite.sh" plan plans/effort-marker.txt
done
