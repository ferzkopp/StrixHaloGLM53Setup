#!/bin/bash
# Install GLM-5.3-Flash into an install directory: host prerequisites, pinned runtime,
# API key, GTT boot settings, pinned model download, and systemd units (glm53 enabled
# at boot). Only the serving files are copied there; the clone records the location in
# its install-dir file for the benchmark scripts. Nothing is started before the reboot.
# By default a Docker gateway (glm53-gateway) serves port 8000: Traefik, the vLLM
# Semantic Router (reasoning effort per request) and an OpenTelemetry chat archive in
# the log directory; llama-server then listens on 127.0.0.1:8001. --no-gateway serves
# llama-server directly on port 8000 instead.
# The API listens on all interfaces (LAN and Tailscale, API key required) unless
# --local-only is given; --tailscale-only (gateway only) rejects API requests from
# anything but Tailscale and localhost. An active ufw firewall gets matching port 8000 rules.
# --with-vanta (gateway only) routes /mcp and /vanta/ to a VantaMCPd HTTP daemon that is
# already running on this host (Tailscale and localhost only, its HTTP token required).
# Usage: ./setup.sh [--dir DIR] [--local-only | --tailscale-only] [--no-gateway] [--log-dir DIR]
#                   [--with-vanta [--vanta-token FILE]]
#        ./setup.sh --check                      read-only host prerequisite check
set -euo pipefail
ROOT=$(cd "$(dirname "$0")" && pwd)
ARCHIVE=app-b13042-mix-589382b-linux-x64-rocm-gfx1151.tar.gz
SHA256=d5f5032b877438015d6ece84cad99c53dc62c2921bdd5d43b4498a8e95a5bc62
SERVING_FILES=(check-ready.py check-endpoint.py download-model.py install-services.sh
  glm53.service glm53-download.service glm53-gateway.service)
GATEWAY_FILES=(compose.yaml traefik-dynamic.yaml otelcol.yaml chat-archiver.py request-normalizer.py
  vanta-auth.py)
MIN_FREE_GIB=110
PORT=8000
BACKEND_PORT=8001
PRIVATE_RANGES=(10.0.0.0/8 172.16.0.0/12 192.168.0.0/16)
if [ -d /data ]; then DEFAULT_DIR=/data/glm53; else DEFAULT_DIR=$ROOT; fi

fail() { echo "Setup failed: $*" >&2; exit 1; }
usage() { fail "Usage: $0 [--dir DIR] [--local-only | --tailscale-only] [--no-gateway] [--log-dir DIR] [--with-vanta [--vanta-token FILE]] | --check"; }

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
  ip -4 -o addr show dev tailscale0 2>/dev/null | grep -q ' inet 100\.' ||
    fail "--tailscale-only needs a connected Tailscale interface (tailscale0 with a 100.x address)."
  echo "Tailscale interface found; the API will accept Tailscale and localhost clients only."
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
  echo "VantaMCPd token: $VANTA_TOKEN; /mcp and /vanta/ will be Tailscale and localhost only."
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
    if [ "$GATEWAY" = 1 ]; then
      mkdir -p "$TARGET/gateway"
      for file in "${GATEWAY_FILES[@]}"; do
        install -m 0644 "$ROOT/gateway/$file" "$TARGET/gateway/$file"
      done
    fi
  fi
  if [ "$GATEWAY" = 1 ]; then
    mkdir -p "$TARGET/gateway/router" "$TARGET/gateway/state/router-models" \
      "$TARGET/gateway/state/router-data"
    if [ ! -e "$TARGET/gateway/router/config.yaml" ]; then
      install -m 0644 "$ROOT/gateway/router-config.yaml" "$TARGET/gateway/router/config.yaml"
    elif ! cmp -s "$ROOT/gateway/router-config.yaml" "$TARGET/gateway/router/config.yaml"; then
      echo "Keeping the existing $TARGET/gateway/router/config.yaml; it differs from" \
        "$ROOT/gateway/router-config.yaml."
    fi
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
  local host=0.0.0.0
  [ "$LAN" = 1 ] || host=127.0.0.1
  if [ "$GATEWAY" = 1 ]; then
    PUBLIC_HOST=$host
    set_env GLM_HOST 127.0.0.1
    set_env GLM_PORT "$BACKEND_PORT"
  else
    set_env GLM_HOST "$host"
    set_env GLM_PORT "$PORT"
  fi
}

configure_gateway() {
  local vanta_token= profiles=
  if [ "$GATEWAY" != 1 ]; then
    if [ -f gateway/gateway.env ]; then
      sudo -A systemctl disable --now glm53-gateway 2>/dev/null || true
      rm -f gateway/gateway.env
      echo "Gateway disabled; llama-server serves port $PORT directly after the restart."
    fi
    return 0
  fi
  if [ "$VANTA" = 1 ]; then
    vanta_token=$VANTA_TOKEN
    profiles=vanta
  fi
  cat > gateway/gateway.env <<EOF
GLM_DIR=$TARGET
GLM_LOG_DIR=$LOG_DIR
GLM_UID=$(id -u)
GLM_GID=$(id -g)
GLM_PUBLIC_HOST=$PUBLIC_HOST
GLM_ACCESS=$ACCESS
GLM_VANTA=$VANTA
VANTA_TOKEN_FILE=$vanta_token
COMPOSE_PROFILES=$profiles
EOF
  echo "Pulling the pinned gateway images (Traefik, vLLM Semantic Router, OpenTelemetry Collector, Python)."
  (cd gateway && docker_cmd compose --env-file gateway.env -f compose.yaml pull --quiet)
}

configure_firewall() {
  local range
  [ "$LAN" = 1 ] || return 0
  if command -v ufw >/dev/null && sudo -A ufw status | grep -q '^Status: active'; then
    for range in "${PRIVATE_RANGES[@]}"; do
      if [ "$ACCESS" = tailscale ]; then
        sudo -A ufw delete allow proto tcp from "$range" to any port "$PORT" || true
      else
        sudo -A ufw allow proto tcp from "$range" to any port "$PORT" comment glm53
      fi
    done
    sudo -A ufw allow in on tailscale0 proto tcp to any port "$PORT" comment glm53
  elif [ "$ACCESS" = lan ] && python3 - <<'PY'
import ipaddress, json, subprocess, sys
links = json.loads(subprocess.run(["ip", "-4", "-j", "addr", "show"], capture_output=True,
                                  text=True, check=True).stdout)
sys.exit(0 if any(ipaddress.ip_address(a["local"]).is_global
                  for link in links for a in link.get("addr_info", [])) else 1)
PY
  then
    echo "WARNING: this host has a public IPv4 address and no active ufw firewall; port $PORT" \
      "will be reachable from the internet (API key still required). Use --local-only or a firewall." >&2
  fi
}

TARGET=
LAN=1
ACCESS=lan
VANTA=0
VANTA_TOKEN=$HOME/.config/vanta/http-token
GATEWAY=1
LOG_DIR=
PUBLIC_HOST=
while [ $# -gt 0 ]; do
  case "$1" in
    --check)
      [ $# = 1 ] && [ -z "$TARGET" ] && [ "$LAN" = 1 ] || usage
      check_hardware
      check_software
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
    --local-only) LAN=0; shift ;;
    --tailscale-only) ACCESS=tailscale; shift ;;
    --with-vanta) VANTA=1; shift ;;
    --vanta-token)
      [ $# -ge 2 ] && [ -n "$2" ] || usage
      VANTA=1
      VANTA_TOKEN=$2
      shift 2
      ;;
    --no-gateway) GATEWAY=0; shift ;;
    *) usage ;;
  esac
done
if [ "$ACCESS" = tailscale ]; then
  [ "$LAN" = 1 ] || fail "--tailscale-only and --local-only cannot be combined."
  [ "$GATEWAY" = 1 ] || fail "--tailscale-only needs the gateway; remove --no-gateway."
fi
[ "$VANTA" = 0 ] || [ "$GATEWAY" = 1 ] || fail "--with-vanta needs the gateway; remove --no-gateway."

[ "$(id -u)" != 0 ] || fail "Run setup as the normal user who will own the installation, not as root."
check_hardware
[ "$ACCESS" != tailscale ] || check_tailscale
[ "$VANTA" = 0 ] || check_vanta
choose_dir
command -v apt-get >/dev/null || fail "Automatic dependency installation supports Ubuntu/Debian with apt-get."
command -v sudo >/dev/null || fail "sudo is required to install host prerequisites."
sudo -A apt-get update
sudo -A apt-get install -y ca-certificates curl git python3 tar
check_software
[ "$GATEWAY" != 1 ] || install_docker
# Keep the sudo timestamp alive during the long model download (no effect with askpass).
while sudo -n -v 2>/dev/null; do sleep 60; done >/dev/null 2>&1 &
SUDO_KEEPALIVE=$!
trap 'kill "$SUDO_KEEPALIVE" 2>/dev/null || true' EXIT

prepare_dir
check_space
[ "$GATEWAY" != 1 ] || prepare_log_dir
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
sudo -A systemctl enable glm53
[ "$GATEWAY" != 1 ] || sudo -A systemctl enable glm53-gateway
if systemctl is-active --quiet glm53; then
  STATE="glm53 is enabled at boot and currently running; the reboot applies the updated units."
else
  STATE="glm53 is enabled at boot; nothing has been started yet."
fi
if [ "$ACCESS" = tailscale ]; then
  REACH="reachable from localhost and Tailscale only (--tailscale-only; /health stays open)"
elif [ "$LAN" = 1 ]; then
  REACH="reachable from localhost, the LAN and Tailscale"
else
  REACH="reachable from localhost only (--local-only)"
fi
if [ "$GATEWAY" = 1 ]; then
  SERVING="  - glm53-gateway starts Traefik on port $PORT, the vLLM Semantic Router (it downloads
    its 1.2 GB decision model on first start) and the OpenTelemetry chat archive in
    $LOG_DIR/otel. llama-server listens on 127.0.0.1:$BACKEND_PORT behind it.
  - The API serves model glm-5.3-flash on port $PORT, $REACH;
    /v1 picks the reasoning effort per request, /direct/v1 keeps the client's."
  if [ "$VANTA" = 1 ]; then
    SERVING+="
  - VantaMCPd is routed at /mcp and /vanta/ (Tailscale and localhost only; key:
    $VANTA_TOKEN). Set monitoring.trustedOrigins and publicUrl in its inventory."
  fi
else
  SERVING="  - The API serves model glm-5.3-flash on port $PORT, $REACH."
fi

cat <<EOF

Setup complete. Installation: $TARGET (service user $(id -un)).
$STATE After a reboot:
  - The kernel applies the 120 GiB GTT ceiling.
  - glm53 starts automatically, checks GTT, free RAM and model files, then loads the
    model (about 75 seconds). /health returns 503 while loading and 200 when ready.
$SERVING
    The key is in $TARGET/api-key; tuning settings are in $TARGET/server.env.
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
