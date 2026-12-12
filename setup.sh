#!/bin/bash
# Prepare the host and pinned runtime; model download and service activation are separate.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")" && pwd)
ARCHIVE=app-b13042-mix-589382b-linux-x64-rocm-gfx1151.tar.gz
SHA256=d5f5032b877438015d6ece84cad99c53dc62c2921bdd5d43b4498a8e95a5bc62

fail() { echo "Setup failed: $*" >&2; exit 1; }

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

case "${1:-}" in
  --check)
    [ $# = 1 ] || fail "Usage: $0 [--check]"
    check_hardware
    check_software
    exit 0
    ;;
  "") ;;
  *) fail "Usage: $0 [--check]" ;;
esac

check_hardware
command -v apt-get >/dev/null || fail "Automatic dependency installation supports Ubuntu/Debian with apt-get."
command -v sudo >/dev/null || fail "sudo is required to install host prerequisites."
sudo -A apt-get update
sudo -A apt-get install -y ca-certificates curl git python3 tar
check_software

cd "$ROOT"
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

GTT_CONFIG=/etc/default/grub.d/99-glm53-gtt.cfg
if [ -e "$GTT_CONFIG" ] && ! cmp -s 99-glm53-gtt.cfg "$GTT_CONFIG"; then
  fail "$GTT_CONFIG already exists with different settings; reconcile it manually before continuing."
fi
sudo -A install -D -m 0644 99-glm53-gtt.cfg "$GTT_CONFIG"
sudo -A update-grub
echo "Setup complete. Next: python3 download-model.py"
echo "Then: ./install-services.sh && sudo -A systemctl enable glm53"
echo "Finally reboot to apply GTT settings and start inference. Nothing has been started yet."
