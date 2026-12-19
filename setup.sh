#!/bin/bash
# Install GLM-5.3-Flash into an install directory: host prerequisites, pinned runtime,
# API key, GTT boot settings, pinned model download, and systemd units (glm53 enabled
# at boot). Only the serving files are copied there; the clone records the location in
# its install-dir file for the benchmark scripts. Nothing is started before the reboot.
# A Docker gateway (glm53-gateway) serves port 8000: Traefik, the vLLM Semantic Router
# (reasoning effort per request), a key injector and an OpenTelemetry chat archive in the
# log directory; llama-server listens on 127.0.0.1:8001 behind it. A monitoring stack
# (Grafana at /grafana/, Prometheus, Loki, Grafana Alloy for journald and Vanta logs,
# node_exporter and an amdgpu exporter) runs in the same project on loopback.
# The tailnet is the security boundary. Tailscale must be connected: Traefik listens only
# on this host's Tailscale address and on loopback, admits only Tailscale and localhost
# clients, and adds the backend keys itself, so clients send none. Nothing listens on the
# LAN (SSH is not changed). An active ufw firewall allows port 8000 on tailscale0 only.
# --with-vanta routes /mcp and /vanta/ to a VantaMCPd HTTP daemon that is already running
# on this host; the gateway adds its HTTP token to /mcp requests, and Grafana shows its
# audit log (--vanta-logs DIR if not found in Vanta's configuration).
# --vision URL has a vision model (such as VantaMCPd's vision-inference module) describe
# chat images for GLM; its key is <install dir>/vision-api-key unless --vision-key FILE.
# Usage: ./setup.sh [--dir DIR] [--log-dir DIR]
#                   [--with-vanta [--vanta-token FILE] [--vanta-logs DIR]]
#                   [--vision URL [--vision-model ID] [--vision-key FILE]]
#        ./setup.sh --check                      read-only host prerequisite check
set -euo pipefail
ROOT=$(cd "$(dirname "$0")" && pwd)
ARCHIVE=app-b13042-mix-589382b-linux-x64-rocm-gfx1151.tar.gz
SHA256=d5f5032b877438015d6ece84cad99c53dc62c2921bdd5d43b4498a8e95a5bc62
SERVING_FILES=(check-ready.py check-endpoint.py download-model.py install-services.sh chat-template.py
  glm53.service glm53-download.service glm53-gateway.service)
GATEWAY_FILES=(compose.yaml traefik-dynamic.yaml otelcol.yaml chat-archiver.py request-normalizer.py
  key-injector.py prometheus.yaml loki.yaml alloy.alloy gpu-exporter.py)
STATE_DIRS=(router-models router-data prometheus loki alloy grafana no-vanta-logs)
MIN_FREE_GIB=110
PORT=8000
BACKEND_PORT=8001
# LAN rules written by earlier versions; setup removes them.
PRIVATE_RANGES=(10.0.0.0/8 172.16.0.0/12 192.168.0.0/16)
if [ -d /data ]; then DEFAULT_DIR=/data/glm53; else DEFAULT_DIR=$ROOT; fi

fail() { echo "Setup failed: $*" >&2; exit 1; }
usage() { fail "Usage: $0 [--dir DIR] [--log-dir DIR] [--with-vanta [--vanta-token FILE] [--vanta-logs DIR]] [--vision URL [--vision-model ID] [--vision-key FILE]] | --check"; }

check_hardware() {
  [ "$(uname -m)" = x86_64 ] || fail "An x86_64 Strix Halo host is required."
  awk '/^MemTotal:/ { found = 1; if ($2 < 120 * 1024 * 1024) exit 1 }
       END { if (!found) exit 1 }' /proc/meminfo ||
    fail "At least 120 GiB usable RAM is required on a 128 GB device; reduce the BIOS UMA reservation (tested: 2 GiB)."
  [ -c /dev/kfd ] || fail "/dev/kfd is missing. Install a Linux kernel with Strix Halo amdgpu/KFD support first."
  local vendor amd=0
  for vendor in /sys/class/drm/card*/device/vendor; do
    [ -f "$vendor" ] || continue
    if [ "$(cat "$vendor")" = 0x1002 ]; then amd=1; fi
  done
  [ "$amd" = 1 ] || fail "No AMD GPU exposed by the kernel."
  echo "Host checks passed. Target hardware: 128 GB Strix Halo (gfx1151)."
}

check_software() {
  local command
  for command in curl python3 tar sha256sum git update-grub; do
    command -v "$command" >/dev/null || fail "Missing $command; run ./setup.sh on Ubuntu with GRUB."
  done
  python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else "Python 3.11 or newer is required")'
  getent group render >/dev/null || fail "The render group is missing; check the GPU driver installation."
  getent group video >/dev/null || fail "The video group is missing; check the GPU driver installation."
  [ "$(getconf PAGESIZE)" = 4096 ] || fail "The provided GTT settings require 4 KiB pages."
  echo "Software prerequisites passed."
  echo "GTT must be at least 110 GiB after reboot; check-ready.py also checks free RAM and model files."
}

check_tailscale() {
  TAILSCALE_IP=$(ip -4 -o addr show dev tailscale0 2>/dev/null |
    awk '{ sub(/\/.*/, "", $4); print $4; exit }')
  python3 -c 'import ipaddress, sys
sys.exit(ipaddress.ip_address(sys.argv[1]) not in ipaddress.ip_network("100.64.0.0/10"))' \
    "${TAILSCALE_IP:-none}" 2>/dev/null ||
    fail "Tailscale must be connected (tailscale0 with a 100.x address): install it from https://tailscale.com/download/linux and run 'sudo -A tailscale up'."
  systemctl is-enabled --quiet tailscaled 2>/dev/null ||
    echo "WARNING: tailscaled is not enabled at boot; the gateway needs it: sudo -A systemctl enable tailscaled" >&2
  TAILSCALE_NAME=$(tailscale status --json 2>/dev/null | python3 -c '
import json, sys
print((json.load(sys.stdin).get("Self") or {}).get("DNSName", "").rstrip("."))' 2>/dev/null || true)
  [[ "$TAILSCALE_NAME" =~ ^[A-Za-z0-9.-]+$ ]] || TAILSCALE_NAME=$TAILSCALE_IP
  echo "Tailscale address: $TAILSCALE_IP ($TAILSCALE_NAME); the API will listen there and on 127.0.0.1 only."
}

# VantaMCPd's audit log directory: --vanta-logs, else monitoring.logDir from the config
# file of the running vantamcpd service, else Vanta's default ~/.vanta/logs.
find_vanta_logs() {
  if [ -z "$VANTA_LOGS" ]; then
    VANTA_LOGS=$(systemctl show vantamcpd -p Environment --value 2>/dev/null | python3 -c '
import json, os, shlex, sys
env = dict(item.split("=", 1) for item in shlex.split(sys.stdin.read()) if "=" in item)
log_dir = "~/.vanta/logs"
try:
    with open(env["VANTA_CONFIG"]) as handle:
        log_dir = json.load(handle).get("monitoring", {}).get("logDir") or log_dir
except (KeyError, OSError, ValueError):
    pass
print(log_dir)' 2>/dev/null || echo "~/.vanta/logs")
  fi
  VANTA_LOGS=$(realpath -m -- "${VANTA_LOGS/#\~/$HOME}")
  [[ "$VANTA_LOGS" =~ ^/[A-Za-z0-9_./-]+$ ]] ||
    fail "Use a Vanta log directory without spaces or special characters (got '$VANTA_LOGS')."
  if [ -d "$VANTA_LOGS" ] && [ -r "$VANTA_LOGS" ]; then
    echo "VantaMCPd audit logs: $VANTA_LOGS (shipped to Loki)."
  else
    echo "WARNING: VantaMCPd audit log directory $VANTA_LOGS is missing or unreadable; Grafana shows no Vanta logs (set it with --vanta-logs DIR)." >&2
    VANTA_LOGS=
  fi
}

check_vanta() {
  VANTA_TOKEN=$(realpath -m -- "${VANTA_TOKEN/#\~/$HOME}")
  [[ "$VANTA_TOKEN" =~ ^/[A-Za-z0-9_./-]+$ ]] ||
    fail "Use a Vanta token path without spaces or special characters (got '$VANTA_TOKEN')."
  [ -s "$VANTA_TOKEN" ] && [ -r "$VANTA_TOKEN" ] ||
    fail "--with-vanta needs the VantaMCPd HTTP token at $VANTA_TOKEN (set up VantaMCPd's HTTP service first, or pass --vanta-token FILE)."
  [ "$(stat -c %U "$VANTA_TOKEN")" = "$(id -un)" ] && [ $((8#$(stat -c %a "$VANTA_TOKEN") & 077)) = 0 ] ||
    fail "$VANTA_TOKEN must be owned by $(id -un) with mode 0600."
  if command -v curl >/dev/null && ! curl -s -o /dev/null --max-time 3 http://127.0.0.1:8092/mcp; then
    echo "WARNING: VantaMCPd is not answering on 127.0.0.1:8092; /mcp returns 502 until it runs." >&2
  fi
  echo "VantaMCPd token: $VANTA_TOKEN; the gateway adds it to /mcp requests."
  find_vanta_logs
}

choose_dir() {
  if [ -z "$TARGET" ]; then
    if [ -t 0 ]; then
      read -r -p "Install directory [$DEFAULT_DIR]: " TARGET || TARGET=
    fi
    TARGET=${TARGET:-$DEFAULT_DIR}
  fi
  TARGET=$(realpath -m -- "${TARGET/#\~/$HOME}")
  [[ "$TARGET" =~ ^/[A-Za-z0-9_./-]+$ && "$TARGET" != / ]] ||
    fail "Use an absolute install directory without spaces or special characters (got '$TARGET')."
  echo "Install directory: $TARGET"
}

prepare_dir() {
  local user group
  user=$(id -un)
  group=$(id -gn)
  if [ ! -d "$TARGET" ]; then
    [ ! -e "$TARGET" ] || fail "$TARGET exists and is not a directory."
    mkdir -p "$TARGET" 2>/dev/null || sudo -A install -d -m 0755 -o "$user" -g "$group" "$TARGET"
  fi
  [ "$(stat -c %U "$TARGET")" = "$user" ] && [ -w "$TARGET" ] ||
    fail "$TARGET must be owned and writable by $user, who will run the services."
}

prepare_log_dir() {
  if [ -z "$LOG_DIR" ]; then
    if [ -d /data ]; then LOG_DIR=/data/logs; else LOG_DIR=$TARGET/logs; fi
  fi
  LOG_DIR=$(realpath -m -- "${LOG_DIR/#\~/$HOME}")
  [[ "$LOG_DIR" =~ ^/[A-Za-z0-9_./-]+$ && "$LOG_DIR" != / ]] ||
    fail "Use an absolute log directory without spaces or special characters (got '$LOG_DIR')."
  if [ ! -d "$LOG_DIR" ]; then
    mkdir -p "$LOG_DIR" 2>/dev/null ||
      sudo -A install -d -m 0755 -o "$(id -un)" -g "$(id -gn)" "$LOG_DIR"
  fi
  [ -w "$LOG_DIR" ] || fail "$LOG_DIR must be writable by $(id -un)."
  mkdir -p "$LOG_DIR/otel"
  echo "Log directory: $LOG_DIR (OpenTelemetry files in $LOG_DIR/otel)"
}

docker_cmd() {
  if docker info >/dev/null 2>&1; then docker "$@"; else sudo -A docker "$@"; fi
}

install_docker() {
  if command -v docker >/dev/null && docker compose version >/dev/null 2>&1; then
    echo "Docker with the compose plugin is installed."
  else
    sudo -A apt-get install -y docker.io docker-compose-v2
  fi
  sudo -A systemctl enable --now docker
}

check_space() {
  local avail_kib present_kib=0
  [ ! -f "$TARGET/models/verified" ] || return 0
  avail_kib=$(df --output=avail -k "$TARGET" | tail -n 1)
  [ ! -d "$TARGET/models" ] || present_kib=$(du -sk "$TARGET/models" | cut -f 1)
  [ $((avail_kib + present_kib)) -ge $((MIN_FREE_GIB * 1024 * 1024)) ] ||
    fail "$TARGET needs about $MIN_FREE_GIB GiB free for the model and runtime ($((avail_kib / 1024 / 1024)) GiB available)."
}

install_files() {
  local file mode
  if [ "$TARGET" != "$ROOT" ]; then
    for file in "${SERVING_FILES[@]}"; do
      mode=0644
      [ ! -x "$ROOT/$file" ] || mode=0755
      install -m "$mode" "$ROOT/$file" "$TARGET/$file"
    done
    if [ ! -e "$TARGET/server.env" ]; then
      install -m 0644 "$ROOT/server.env" "$TARGET/server.env"
    elif ! cmp -s "$ROOT/server.env" "$TARGET/server.env"; then
      echo "Keeping the existing $TARGET/server.env; it differs from $ROOT/server.env."
    fi
    mkdir -p "$TARGET/gateway"
    for file in "${GATEWAY_FILES[@]}"; do
      install -m 0644 "$ROOT/gateway/$file" "$TARGET/gateway/$file"
    done
    # Provisioned Grafana data sources and dashboards mirror the clone.
    rm -rf "$TARGET/gateway/grafana"
    cp -r "$ROOT/gateway/grafana" "$TARGET/gateway/grafana"
  fi
  # Replaced by key-injector.py.
  rm -f "$TARGET/gateway/vanta-auth.py"
  mkdir -p "$TARGET/gateway/router"
  for dir in "${STATE_DIRS[@]}"; do
    mkdir -p "$TARGET/gateway/state/$dir"
  done
  if [ ! -e "$TARGET/gateway/router/config.yaml" ]; then
    install -m 0644 "$ROOT/gateway/router-config.yaml" "$TARGET/gateway/router/config.yaml"
  elif ! cmp -s "$ROOT/gateway/router-config.yaml" "$TARGET/gateway/router/config.yaml"; then
    echo "Keeping the existing $TARGET/gateway/router/config.yaml; it differs from" \
      "$ROOT/gateway/router-config.yaml."
  fi
  echo "$TARGET" > "$ROOT/install-dir"
}

set_env() {
  if grep -q "^$1=" server.env; then
    sed -i "s/^$1=.*/$1=$2/" server.env
  else
    echo "$1=$2" >> server.env
  fi
}

set_listen_host() {
  set_env GLM_HOST 127.0.0.1
  set_env GLM_PORT "$BACKEND_PORT"
}

configure_gateway() {
  local vanta_token= vanta_logs= vision_key= adm_gid
  if [ "$VANTA" = 1 ]; then
    vanta_token=$VANTA_TOKEN
    vanta_logs=$VANTA_LOGS
  fi
  # Optional vision model (docs/vision.md): the request normalizer has it describe images.
  if [ -n "$VISION_URL" ]; then
    vision_key=$(realpath -m -- "${VISION_KEY:-$TARGET/vision-api-key}")
    [[ "$vision_key" =~ ^/[A-Za-z0-9_./-]+$ ]] ||
      fail "Use a vision key path without spaces or special characters (got '$vision_key')."
    [ -s "$vision_key" ] && [ "$(stat -c %U "$vision_key")" = "$(id -un)" ] &&
      [ $((8#$(stat -c %a "$vision_key") & 077)) = 0 ] ||
      fail "--vision needs the vision model's key in $vision_key, owned by $(id -un) with mode 0600 (see docs/vision.md)."
    curl -fsS -o /dev/null --max-time 5 "${VISION_URL%/v1}/health" ||
      echo "WARNING: the vision model at $VISION_URL is not answering; images become notes until it does." >&2
    echo "Vision model: $VISION_MODEL at $VISION_URL describes chat images (key $vision_key)."
  fi
  # Ubuntu grants the adm group read access to the journal; Alloy runs with it.
  adm_gid=$(getent group adm | cut -d: -f3)
  cat > gateway/gateway.env <<EOF
GLM_DIR=$TARGET
GLM_LOG_DIR=$LOG_DIR
GLM_UID=$(id -u)
GLM_GID=$(id -g)
GLM_ADM_GID=${adm_gid:-4}
GLM_TAILSCALE_IP=$TAILSCALE_IP
GLM_TAILSCALE_NAME=$TAILSCALE_NAME
GLM_VANTA=$VANTA
VANTA_TOKEN_FILE=$vanta_token
VANTA_LOG_DIR=$vanta_logs
VISION_URL=$VISION_URL
VISION_MODEL=$VISION_MODEL
VISION_KEY_FILE=$vision_key
EOF
  echo "Pulling the pinned gateway images (Traefik, vLLM Semantic Router, OpenTelemetry Collector," \
    "Python, Grafana, Prometheus, Loki, Alloy, node_exporter)."
  (cd gateway && docker_cmd compose --env-file gateway.env -f compose.yaml pull --quiet)
}

configure_firewall() {
  local range
  if ! command -v ufw >/dev/null || ! sudo -A ufw status | grep -q '^Status: active'; then
    return 0
  fi
  for range in "${PRIVATE_RANGES[@]}"; do
    sudo -A ufw delete allow proto tcp from "$range" to any port "$PORT" >/dev/null 2>&1 || true
  done
  sudo -A ufw allow in on tailscale0 proto tcp to any port "$PORT" comment glm53
}

TARGET=
VANTA=0
VANTA_TOKEN=$HOME/.config/vanta/http-token
VANTA_LOGS=
VISION_URL=
VISION_MODEL=qwen3.5-9b-q8_0
VISION_KEY=
LOG_DIR=
TAILSCALE_IP=
TAILSCALE_NAME=
while [ $# -gt 0 ]; do
  case "$1" in
    --check)
      [ $# = 1 ] && [ -z "$TARGET$LOG_DIR" ] && [ "$VANTA" = 0 ] || usage
      check_hardware
      check_software
      check_tailscale
      exit 0
      ;;
    --dir)
      [ $# -ge 2 ] && [ -n "$2" ] || usage
      TARGET=$2
      shift 2
      ;;
    --log-dir)
      [ $# -ge 2 ] && [ -n "$2" ] || usage
      LOG_DIR=$2
      shift 2
      ;;
    --local-only | --tailscale-only | --no-gateway)
      fail "$1 was removed: the gateway always serves the Tailscale address and localhost only."
      ;;
    --with-vanta) VANTA=1; shift ;;
    --vanta-token)
      [ $# -ge 2 ] && [ -n "$2" ] || usage
      VANTA=1
      VANTA_TOKEN=$2
      shift 2
      ;;
    --vanta-logs)
      [ $# -ge 2 ] && [ -n "$2" ] || usage
      VANTA=1
      VANTA_LOGS=$2
      shift 2
      ;;
    --vision)
      [ $# -ge 2 ] && [[ "$2" =~ ^http://[A-Za-z0-9.-]+(:[0-9]+)?/v1$ ]] ||
        fail "--vision needs the vision model's base URL, such as http://192.168.42.18:8100/v1."
      VISION_URL=$2
      shift 2
      ;;
    --vision-model)
      [ $# -ge 2 ] && [[ "$2" =~ ^[A-Za-z0-9._:/-]+$ ]] || usage
      VISION_MODEL=$2
      shift 2
      ;;
    --vision-key)
      [ $# -ge 2 ] && [ -n "$2" ] || usage
      VISION_KEY=$(realpath -m -- "${2/#\~/$HOME}")
      shift 2
      ;;
    *) usage ;;
  esac
done

[ "$(id -u)" != 0 ] || fail "Run setup as the normal user who will own the installation, not as root."
check_hardware
check_tailscale
[ "$VANTA" = 0 ] || check_vanta
choose_dir
command -v apt-get >/dev/null || fail "Automatic dependency installation supports Ubuntu/Debian with apt-get."
command -v sudo >/dev/null || fail "sudo is required to install host prerequisites."
sudo -A apt-get update
sudo -A apt-get install -y ca-certificates curl git python3 tar
check_software
install_docker
# Keep the sudo timestamp alive during the long model download (no effect with askpass).
while sudo -n -v 2>/dev/null; do sleep 60; done >/dev/null 2>&1 &
SUDO_KEEPALIVE=$!
trap 'kill "$SUDO_KEEPALIVE" 2>/dev/null || true' EXIT

prepare_dir
check_space
prepare_log_dir
install_files

cd "$TARGET"
mkdir -p downloads runtime models
if [ ! -f "downloads/$ARCHIVE" ]; then
  curl --fail --location --retry 8 --continue-at - \
    --output "downloads/$ARCHIVE.partial" \
    "https://github.com/unslothai/llama.cpp/releases/download/b13042-mix-589382b/$ARCHIVE"
  echo "$SHA256  downloads/$ARCHIVE.partial" | sha256sum --check
  mv "downloads/$ARCHIVE.partial" "downloads/$ARCHIVE"
else
  echo "$SHA256  downloads/$ARCHIVE" | sha256sum --check
fi
tar --no-same-owner -xzf "downloads/$ARCHIVE" -C runtime
[ -x runtime/llama-server ] || fail "The archive did not provide runtime/llama-server."

if [ ! -e api-key ]; then
  (umask 077; python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > api-key)
fi
[ -s api-key ] || fail "api-key is empty; remove it and rerun setup."
chmod 600 api-key
# Grafana reads it only when it creates its database; later changes need
# 'grafana cli admin reset-admin-password' (see docs/monitoring.md).
if [ ! -e grafana-admin-password ]; then
  (umask 077; python3 -c 'import secrets; print(secrets.token_urlsafe(18))' > grafana-admin-password)
fi
chmod 600 grafana-admin-password
set_listen_host
configure_firewall
configure_gateway

GTT_CONFIG=/etc/default/grub.d/99-glm53-gtt.cfg
if [ -e "$GTT_CONFIG" ] && ! cmp -s "$ROOT/99-glm53-gtt.cfg" "$GTT_CONFIG"; then
  fail "$GTT_CONFIG already exists with different settings; reconcile it manually before continuing."
fi
sudo -A install -D -m 0644 "$ROOT/99-glm53-gtt.cfg" "$GTT_CONFIG"
sudo -A update-grub

REVISION=$(python3 -c 'import runpy, sys; print(runpy.run_path(sys.argv[1])["REVISION"])' download-model.py)
if [ "$(cat models/verified 2>/dev/null)" = "$REVISION" ]; then
  echo "Model revision $REVISION is already verified; skipping download."
else
  echo "Downloading the pinned model (about 95 GiB); this can take an hour or more. Rerun setup to resume."
  python3 -u download-model.py
fi

GLM_DIR="$TARGET" ./install-services.sh
sudo -A systemctl enable glm53 glm53-gateway
if systemctl is-active --quiet glm53; then
  STATE="glm53 is enabled at boot and currently running; the reboot applies the updated units."
else
  STATE="glm53 is enabled at boot; nothing has been started yet."
fi
SERVING="  - glm53-gateway starts Traefik on $TAILSCALE_IP:$PORT and 127.0.0.1:$PORT, the vLLM
    Semantic Router (it downloads its 1.2 GB decision model on first start), the key
    injector and the OpenTelemetry chat archive in $LOG_DIR/otel. llama-server listens
    on 127.0.0.1:$BACKEND_PORT behind it. Nothing listens on the LAN.
  - The API serves model glm-5.3-flash to Tailscale and localhost clients without a
    client key; /v1 picks the reasoning effort per request, /direct/v1 keeps the client's.
  - Grafana: http://$TAILSCALE_NAME:$PORT/grafana/ (read-only without login; admin
    password in $TARGET/grafana-admin-password)."
if [ "$VANTA" = 1 ]; then
  SERVING+="
  - VantaMCPd is routed at /mcp and /vanta/ (the gateway adds the token from
    $VANTA_TOKEN). Set monitoring.trustedOrigins and publicUrl in its inventory."
fi

cat <<EOF

Setup complete. Installation: $TARGET (service user $(id -un)).
$STATE After a reboot:
  - The kernel applies the 120 GiB GTT ceiling.
  - glm53 starts automatically, checks GTT, free RAM and model files, then loads the
    model (about 75 seconds). /health returns 503 while loading and 200 when ready.
$SERVING
    The gateway's model key is in $TARGET/api-key; tuning settings are in $TARGET/server.env.
After the reboot, test the endpoint and list its URLs with:
  python3 $TARGET/check-endpoint.py
Logs: journalctl -u glm53 -f; journalctl -u glm53-gateway -f
EOF
if [ -t 0 ]; then
  read -r -p "Reboot now? [y/N] " answer || answer=
  case "$answer" in
    [Yy]*) sudo -A systemctl reboot; exit 0 ;;
  esac
fi
echo "Reboot when ready: sudo -A reboot"
