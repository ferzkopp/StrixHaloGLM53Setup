# Installation

Everything here is done by `setup.sh`; this page lists what it needs, what it changes and how to check the result. For day-to-day service control, updates and removal, see [Operations](operations.md).

## Hardware and OS prerequisites

Use a **128 GB Strix Halo device** (gfx1151) with a small BIOS UMA reservation
(tested: **2 GiB**), leaving at least 120 GiB visible to Linux. Setup requires
**110 GiB free disk space** for the model, runtime and archive, internet access
and ordinary sudo authorization; passwordless sudo is not needed. Benchmarks
need additional space in the clone.

- **Reference system:** Ubuntu Server **26.10**, x86_64, running Linux
  **7.3** (`7.3.0-15-generic`). Performance was measured here; other Ubuntu and
  kernel versions have not been validated.
- **Installation tools:** the scripts target Ubuntu 24.04 or newer with `apt`,
  `sudo`, **systemd** and **GRUB** (`update-grub`). Non-GRUB bootloaders require
  manual configuration of the GTT kernel parameters.
- **GPU support:** install a kernel and matching firmware with working Strix Halo
  `amdgpu`/KFD support. `/dev/kfd` and the AMD GPU under `/sys/class/drm/` must
  exist, along with the `render` and `video` groups. Kernel 7.3 is not an enforced
  minimum; older kernels must provide the same support.
- **Memory pages:** a **4 KiB page size** is required by the supplied GTT settings.
- **Python:** Python **3.11 or newer** is required; setup installs the distribution's
  `python3` package and checks its version.
- **Tailscale:** install [Tailscale](https://tailscale.com/download/linux), run
  `sudo -A tailscale up`, and keep `tailscaled` enabled at boot. `tailscale0` must have
  a `100.x` address. The API is served only there and on localhost. Setup does not
  install or configure Tailscale.

Check the installed OS, kernel and Tailscale before starting:

```bash
cat /etc/os-release
uname -r
getconf PAGESIZE  # expected: 4096
ls -l /dev/kfd
tailscale ip -4   # expected: this host's 100.x address
```

`setup.sh` checks the host but does **not** install or upgrade the kernel, GPU
firmware, bootloader or Tailscale. Prepare those first and reboot if required. The
downloaded runtime includes ROCm libraries; no separate ROCm SDK is required.

## Pinned runtime and model

Setup downloads and verifies these artifacts:

| Artifact | Pin / verification |
|---|---|
| Runtime | Unsloth `b13042-mix-589382b`, `linux-x64-rocm-gfx1151` |
| Runtime archive SHA256 | `d5f5032b877438015d6ece84cad99c53dc62c2921bdd5d43b4498a8e95a5bc62` |
| Model | `unsloth/GLM-5.3-Flash-GGUF`, `UD-IQ2_XXS` |
| Model revision | `a38483c8cd5df544f53d70fb281afe97369d5ab6` |
| Model shards | 4; 101,844,951,904 bytes total. `download-model.py` checks each size and SHA256. |

## Clone, install, reboot

Install `git` if needed:
`sudo -A apt-get update && sudo -A apt-get install -y git` if needed.

Run as the installation owner, **not root**. The clone can live anywhere.
`setup.sh` asks for a permanent **install directory** (absolute path, no spaces or
special characters): `/data/glm53` if `/data` exists, otherwise the clone.
If needed, setup creates the directory with sudo and makes you its owner.
Services run as that owner.

```bash
git clone https://github.com/ferzkopp/StrixHaloGLM53Setup.git
cd StrixHaloGLM53Setup

# Optional read-only prerequisite check.
./setup.sh --check

# In a normal terminal, authorize sudo first (skip if askpass is configured).
sudo -v

# Full installation; asks for the install directory (or pass --dir DIR).
./setup.sh
```

Options:

- `--with-vanta [--vanta-token FILE] [--vanta-logs DIR]` (off by default): route `/mcp`
  and `/vanta/` to a [VantaMCPd](https://github.com/ferzkopp/VantaMCPd) HTTP daemon
  already running on this host, and ship its audit log to Grafana; see
  [VantaMCPd](vanta.md).
- `--vision URL [--vision-model ID] [--vision-key FILE]` (off by default): have a vision
  model, such as VantaMCPd's vision-inference module, describe chat images for GLM; see
  [Vision model](vision.md).
- `--log-dir DIR`: log directory (default: `/data/logs` if `/data` exists,
  otherwise `logs/` in the install directory).

The former `--local-only`, `--tailscale-only` and `--no-gateway` options were removed:
the gateway always serves the Tailscale address and localhost only.

`setup.sh` performs these steps, in order:

1. Checks that Tailscale is connected and records this host's Tailscale address and
   MagicDNS name. Installs
   `ca-certificates`, `curl`, `git`, `python3` and `tar` through apt, and `docker.io` and
   `docker-compose-v2` unless Docker with the compose plugin is already installed.
2. Copies the serving files (`check-ready.py`, `check-endpoint.py`, `download-model.py`,
   `chat-template.py`, `install-services.sh`, the unit templates, `server.env` and the
   `gateway/` files) into
   the install directory. It records that directory in the clone's `install-dir` file,
   which the benchmark scripts read.
3. Downloads the pinned runtime, verifies its SHA256 and extracts it to `runtime/`.
4. Generates a fresh model key (`api-key`, mode 0600), which only the gateway uses, and
   a Grafana admin password (`grafana-admin-password`, mode 0600).
5. Sets the listen addresses: llama-server on `127.0.0.1:8001`, Traefik on port 8000 of
   the Tailscale address and `127.0.0.1`. If ufw is active, it allows port 8000 on
   `tailscale0` and removes LAN rules from earlier versions (see
   [Security model](security.md)).
6. Writes `gateway/gateway.env` and pulls the pinned gateway and monitoring images (see
   [Gateway](gateway.md) and
   [Monitoring](monitoring.md)).
7. Installs the GTT drop-in and runs `update-grub`.
8. Downloads all four pinned model shards into `models/`. Partial files resume, and
   each shard's SHA256 is verified.
9. Installs the systemd units for the install directory and its owner and enables
   `glm53` and `glm53-gateway` at boot.
10. Summarizes startup expectations and offers to reboot.

The model download can take an hour or more. If interrupted, rerun `./setup.sh`
with the same directory to resume. **Do not reboot until setup completes.**
`glm53-download` is installed for manual recovery, **not enabled at boot**,
so downloads cannot block startup.

`setup.sh` can be rerun with the same directory. It refreshes the scripts and units,
preserves an existing nonempty model key, a locally edited `server.env` (except
`GLM_HOST` and `GLM_PORT`) and a locally edited router configuration, and verifies a
cached runtime archive. It skips verified model revisions and refuses to
overwrite a conflicting GTT drop-in.

Scripts use sudo's askpass mechanism (`sudo -A`). Configure `SUDO_ASKPASS`, or run
`sudo -v` in your terminal first; setup keeps authorization alive during downloads.

The GTT drop-in sets a **120 GiB ceiling**, not a reservation. It assumes 4 KiB
pages and requires a reboot. The inference service has a 116 GiB cgroup cap,
no swap, and the `render` and `video` supplementary groups. Setup makes no sudoers
changes. Network changes are limited to listen addresses and, if ufw is already
active, the port 8000 rules above; SSH and the Tailscale configuration are not touched.

## Verify after reboot

```bash
python3 /data/glm53/check-endpoint.py   # use your install directory
```

`check-endpoint.py` verifies the services and waits up to 300 seconds (adjust with
`--wait`) for model loading, including the router's first-start download. It sends a
short chat request without a client key and checks the answer, loss-preserving
follow-up compatibility (reasoning metadata and an unknown client field, including the
adaptation response header), the routing decision and the archived exchange. It also
checks the [security model](security.md):

- A wrong client key is replaced by the gateway, and llama-server itself still rejects
  requests without the model key.
- The model, gateway and Vanta ports listen only on loopback, except Traefik on the
  Tailscale address, which must still be this host's.
- Each Tailscale URL serves `/v1/models` and Grafana without a key, and every LAN
  address refuses connections to port 8000.

It checks the [monitoring stack](monitoring.md) too: Grafana
shows its dashboards to anonymous visitors but refuses their edits and accepts the admin
password, Prometheus scrapes all targets and receives Traefik's metrics, and Loki holds
journald, Traefik and Vanta logs. It prints the endpoint URLs and the Grafana URL:

```text
Endpoint URLs (OpenAI-compatible, model glm-5.3-flash; no API key needed):
  localhost                http://127.0.0.1:8000/v1
  Tailscale (MagicDNS)     http://<host>.<tailnet>.ts.net:8000/v1
  Tailscale                http://100.x.y.z:8000/v1
```

It exits nonzero if any check fails. Tailnet URLs are tested from the server
itself; Tailscale ACLs decide which devices reach them.

Measured model load time was about 75 seconds. `check-ready.py` blocks startup if
GTT is below 110 GiB, available RAM is below 108 GiB, or verified model files are
missing. Run it manually **only while `glm53` is stopped**. A refused start exits
with code 78 without a restart loop. After fixing the cause, run
`sudo -A systemctl reset-failed glm53 && sudo -A systemctl start glm53`.
If `/dev/kfd` is missing, update the OS kernel/firmware for Strix Halo before
retrying setup. If memory is insufficient, reduce the BIOS UMA reservation and
stop other memory-heavy workloads.
