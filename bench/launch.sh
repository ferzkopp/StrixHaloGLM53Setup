#!/bin/bash
# Launch run-suite.sh as a transient system unit so it survives logout/session loss.
# Usage: ./launch.sh pilot|full [task ...]  or  ./launch.sh plan plans/<file>.txt
# Follow: journalctl -u glm53-bench -f
# The benchmark runs as the owner of this folder (override with GLM_USER).
# UNIT sets the systemd unit name (default glm53-bench) so several runs can coexist.
set -eu
BENCH=$(cd "$(dirname "$0")" && pwd)
RUN_USER=${GLM_USER:-$(stat -c %U "$BENCH")}
RUN_HOME=$(getent passwd "$RUN_USER" | cut -d: -f6)
UNIT=${UNIT:-glm53-bench}
if [ "$(systemctl show "$UNIT" -p LoadState --value)" != not-found ]; then
  sudo -A systemctl reset-failed "$UNIT"
fi
sudo -A systemd-run --unit="$UNIT" --uid="$RUN_USER" --gid="$(id -gn "$RUN_USER")" \
  -p WorkingDirectory="$BENCH" -p Nice=5 -p NoNewPrivileges=yes \
  ${BENCH_MODEL:+--setenv=BENCH_MODEL=$BENCH_MODEL} \
  ${JUDGE_MODEL:+--setenv=JUDGE_MODEL=$JUDGE_MODEL} \
  ${RUN_ID:+--setenv=RUN_ID=$RUN_ID} \
  ${BENCH_CONNECTIONS:+--setenv=BENCH_CONNECTIONS=$BENCH_CONNECTIONS} \
  --setenv=HOME="$RUN_HOME" \
  /bin/bash "$BENCH/run-suite.sh" "$@"
echo "Started. Follow with: journalctl -u $UNIT -f"
