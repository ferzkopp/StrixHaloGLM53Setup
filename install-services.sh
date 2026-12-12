#!/bin/bash
# Render the systemd unit templates (glm53.service, glm53-download.service and, when
# gateway/gateway.env exists, glm53-gateway.service) for this host and install them.
# setup.sh runs this from the install directory. Discovered values (override via
# environment):
#   GLM_DIR      this folder (the install directory)
#   GLM_USER     owner of this folder (the service user)
# Usage: ./install-services.sh            install to /etc/systemd/system + daemon-reload
#        ./install-services.sh --print    render to stdout only
# Units are installed but not enabled or started.
set -euo pipefail
GLM_DIR=${GLM_DIR:-$(cd "$(dirname "$0")" && pwd)}
GLM_USER=${GLM_USER:-$(stat -c %U "$GLM_DIR")}
DOCKER=$(command -v docker || echo /usr/bin/docker)
if [[ ! "$GLM_DIR" =~ ^/[A-Za-z0-9_./-]+$ || ! "$GLM_USER" =~ ^[A-Za-z0-9_.-]+[$]?$ ]]; then
  echo "Use an absolute installation path without spaces or special characters and a valid service user." >&2
  exit 1
fi
if [ $# -gt 1 ] || { [ $# = 1 ] && [ "$1" != --print ]; }; then
  echo "Usage: $0 [--print]" >&2
  exit 1
fi

render() {
  sed -e "s#@GLM_DIR@#$GLM_DIR#g" -e "s#@GLM_USER@#$GLM_USER#g" -e "s#@DOCKER@#$DOCKER#g" "$GLM_DIR/$1"
}

if [ "${1:-}" != --print ]; then
  for required in runtime/llama-server models/verified api-key; do
    if [ ! -s "$GLM_DIR/$required" ]; then
      echo "Missing $required; run setup.sh and download-model.py first." >&2
      exit 1
    fi
  done
  if ! grep -q '^GLM_HOST=[0-9.]\+$' "$GLM_DIR/server.env" ||
     ! grep -q '^GLM_PORT=[0-9]\+$' "$GLM_DIR/server.env"; then
    echo "server.env needs GLM_HOST (0.0.0.0, or 127.0.0.1 for local only or behind the gateway)" \
      "and GLM_PORT (8000, or 8001 behind the gateway)." >&2
    exit 1
  fi
fi
UNITS=(glm53.service glm53-download.service)
[ ! -f "$GLM_DIR/gateway/gateway.env" ] || UNITS+=(glm53-gateway.service)
echo "GLM_DIR=$GLM_DIR GLM_USER=$GLM_USER" >&2
RENDERED=$(mktemp)
trap 'rm -f "$RENDERED"' EXIT
for unit in "${UNITS[@]}"; do
  if [ "${1:-}" = --print ]; then
    echo "### $unit"; render "$unit"
  else
    # A file, not a pipe: sudo-rs does not reliably pass a pipe as /dev/stdin.
    render "$unit" > "$RENDERED"
    sudo -A install -m 0644 -o root -g root "$RENDERED" "/etc/systemd/system/$unit"
    echo "installed /etc/systemd/system/$unit" >&2
  fi
done
[ "${1:-}" = --print ] || sudo -A systemctl daemon-reload
