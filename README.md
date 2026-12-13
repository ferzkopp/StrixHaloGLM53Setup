# GLM-5.3-Flash on Strix Halo

A reproducible setup serving **GLM-5.3-Flash** (2-bit `UD-IQ2_XXS`, 256K context,
MTP speculative decoding) on an **AMD Strix Halo with 128 GB unified memory**.
It provides an authenticated OpenAI-compatible API over LAN or Tailscale.

- **One script installs everything** (`setup.sh`): the pinned llama.cpp ROCm runtime,
  the checksummed model, GTT kernel settings, an API key and systemd services that
  start at boot.
- **Gateway** (optional, enabled by default): Traefik, a
  [vLLM Semantic Router](https://vllm-sr.ai/) CPU classifier that selects reasoning
  effort, and a size-bounded OpenTelemetry archive of chat requests and responses.
- **Clients**: any OpenAI-compatible client, including GitHub Copilot in VS Code
  (see [GitHub Copilot in VS Code](#github-copilot-in-vs-code)).
- **Measured**: decode about 20–28 tokens/s, and a quality benchmark suite with results
  compared against published scores (see [Quality benchmark](#quality-benchmark)).

```mermaid
%%{init: {"flowchart": {"curve": "linear", "nodeSpacing": 30, "rankSpacing": 35}}}%%
flowchart TB
    clients["Clients (LAN / Tailscale)<br/>VS Code Copilot<br/>OpenAI-compatible apps"]
    traefik["Traefik :8000<br/>Public API"]
    normalizer["Request normalizer :8091<br/>Copilot compatibility"]
    router["vLLM Semantic Router<br/>:8899 - Vela 2.0 0.3B (CPU)"]
    archiver["Chat archiver :8090"]
    otel["OpenTelemetry<br/>Collector"]
    llama["llama-server :8001<br/>GLM-5.3-Flash UD-IQ2_XXS<br/>ROCm iGPU - 256K - MTP"]
    logs[("/data/logs/otel<br/>Rotating JSONL files")]

    clients -->|"/v1 or /direct/v1"| traefik
    traefik -->|"/v1"| normalizer
    normalizer -->|"Adapt extensions and preserve context"| router
    router -->|"reasoning_effort: low / high"| llama
    traefik -->|"/direct/v1, /health"| llama
    traefik -. "Request + response tap" .-> archiver
    archiver -. "GenAI events" .-> otel
    traefik -. "OTLP telemetry" .-> otel
    router -. "Traces" .-> otel
    otel -. "Write to disk" .-> logs

    classDef client fill:#f1f5f9,stroke:#64748b,color:#0f172a
    classDef api fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
    classDef inference fill:#ede9fe,stroke:#7c3aed,color:#4c1d95
    classDef telemetry fill:#dcfce7,stroke:#16a34a,color:#14532d
    class clients client
    class traefik,normalizer,router api
    class llama inference
    class archiver,otel,logs telemetry
    linkStyle 0,1,2,3,4 stroke:#2563eb,stroke-width:2px
    linkStyle 5,6,7,8,9 stroke:#16a34a,stroke-width:1.5px
```

**Solid blue arrows** show API traffic; **dashed green arrows** show chat capture
and telemetry (traces, access logs and metrics). All server components run on the
Strix Halo: Traefik, the normalizer, router, archiver and collector in Docker
(`glm53-gateway`), and llama-server as `glm53.service`. API requests require a key;
`/health` does not. The API is public on port 8000; internal API and OTLP listeners
bind to loopback. The router's unauthenticated metrics port is noted under
[Gateway](#gateway-semantic-routing-and-chat-archive).

With `--no-gateway`, llama-server listens on port 8000 directly and the Docker part is
not installed.

## Installation

### Hardware and OS prerequisites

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

Check the installed OS and kernel before starting:

```bash
cat /etc/os-release
uname -r
getconf PAGESIZE  # expected: 4096
ls -l /dev/kfd
```

`setup.sh` checks the host but does **not** install or upgrade the kernel, GPU
firmware or bootloader. Prepare those first and reboot if required. The downloaded
runtime includes ROCm libraries; no separate ROCm SDK is required.

### Pinned runtime and model

Setup downloads and verifies these artifacts:

| Artifact | Pin / verification |
|---|---|
| Runtime | Unsloth `b13042-mix-589382b`, `linux-x64-rocm-gfx1151` |
| Runtime archive SHA256 | `d5f5032b877438015d6ece84cad99c53dc62c2921bdd5d43b4498a8e95a5bc62` |
| Model | `unsloth/GLM-5.3-Flash-GGUF`, `UD-IQ2_XXS` |
| Model revision | `a38483c8cd5df544f53d70fb281afe97369d5ab6` |
| Model shards | 4; 101,844,951,904 bytes total. `download-model.py` checks each size and SHA256. |

### Clone, install, reboot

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

- `--local-only`: bind the API to loopback.
- `--tailscale-only` (gateway only): accept API requests only from Tailscale
  (`100.64.0.0/10`) and localhost; see [Network access](#network-access). Setup
  checks for a connected `tailscale0` interface.
- `--with-vanta [--vanta-token FILE]` (gateway only, off by default): route `/mcp` and
  `/vanta/` to a [VantaMCPd](https://github.com/ferzkopp/VantaMCPd) HTTP daemon already
  running on this host; see [VantaMCPd](#vantamcpd-cluster-tools-over-mcp-optional).
- `--no-gateway`: serve directly on port 8000, without Docker, routing or archive.
- `--log-dir DIR`: log directory (default: `/data/logs` if `/data` exists,
  otherwise `logs/` in the install directory).

`setup.sh` performs these steps, in order:

1. Installs `ca-certificates`, `curl`, `git`, `python3` and `tar` through apt, and for the
   gateway `docker.io` and `docker-compose-v2` unless Docker with the compose plugin is
   already installed.
2. Copies the serving files (`check-ready.py`, `check-endpoint.py`, `download-model.py`,
   `install-services.sh`, the unit templates, `server.env` and the `gateway/` files) into
   the install directory. It records that directory in the clone's `install-dir` file,
   which the benchmark scripts read.
3. Downloads the pinned runtime, verifies its SHA256 and extracts it to `runtime/`.
4. Generates a fresh API key (`api-key`, mode 0600).
5. Sets the listen addresses. With the gateway, llama-server listens on `127.0.0.1:8001`
   and Traefik on port 8000 of all interfaces (`127.0.0.1` with `--local-only`); without
   it, llama-server listens on port 8000 itself. If ufw is active, it allows port 8000
   from the private LAN ranges and on `tailscale0` (see [Network access](#network-access));
   with `--tailscale-only`, only on `tailscale0`.
6. Writes `gateway/gateway.env` and pulls the pinned gateway images (see
   [Gateway](#gateway-semantic-routing-and-chat-archive)).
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
preserves an existing nonempty API key, a locally edited `server.env` (except
`GLM_HOST` and `GLM_PORT`) and a locally edited router configuration, and verifies a
cached runtime archive. It skips verified model revisions and refuses to
overwrite a conflicting GTT drop-in.

Scripts use sudo's askpass mechanism (`sudo -A`). Configure `SUDO_ASKPASS`, or run
`sudo -v` in your terminal first; setup keeps authorization alive during downloads.

The GTT drop-in sets a **120 GiB ceiling**, not a reservation. It assumes 4 KiB
pages and requires a reboot. The inference service has a 116 GiB cgroup cap,
no swap, and the `render` and `video` supplementary groups. Setup makes no sudoers
changes. Network changes are limited to listen addresses and, if ufw is already
active, the port 8000 rules above.

### Verify after reboot

```bash
python3 /data/glm53/check-endpoint.py   # use your install directory
```

`check-endpoint.py` verifies the services and waits up to 300 seconds (adjust with
`--wait`) for model loading, including the router's first-start download. It checks
authentication, the model list and a short chat answer; with the gateway, it also
checks loss-preserving follow-up compatibility (reasoning metadata and an unknown
client field, including the adaptation response header), the routing decision and archived exchange using the
same completion. It tests `/health` on every
LAN and Tailscale address and prints the endpoint URLs. With `--tailscale-only`, it
also checks that LAN addresses reject API requests (403) while Tailscale addresses
pass, and lists only the Tailscale URLs:

```text
Endpoint URLs (OpenAI-compatible, model glm-5.3-flash):
  localhost                http://127.0.0.1:8000/v1
  LAN (eth0)               http://192.168.1.20:8000/v1
  Tailscale (MagicDNS)     http://<host>.<tailnet>.ts.net:8000/v1
  Tailscale                http://100.x.y.z:8000/v1
```

It exits nonzero if any check fails. Remote URLs are tested from the server
itself, so client-side firewalls or routing can still differ.

Measured model load time was about 75 seconds. `check-ready.py` blocks startup if
GTT is below 110 GiB, available RAM is below 108 GiB, or verified model files are
missing. Run it manually **only while `glm53` is stopped**. A refused start exits
with code 78 without a restart loop. After fixing the cause, run
`sudo -A systemctl reset-failed glm53 && sudo -A systemctl start glm53`.
If `/dev/kfd` is missing, update the OS kernel/firmware for Strix Halo before
retrying setup. If memory is insufficient, reduce the BIOS UMA reservation and
stop other memory-heavy workloads.

## Server configuration

- **Context:** 262144 (256K), one slot, q8 KV cache, batch 2048 / ubatch 1024 (`GLM_CTX` and `GLM_UBATCH` in `server.env`).
  - Only 12 of 46 layers keep a KV cache (about 14 KiB per token).
  - 512K was validated too but isn't used: deep prefill is slow, so filling 256K already takes hours.
  - Parallel slots do not raise total throughput on this hardware.
- **MTP:** enabled with `GLM_SPEC_TYPE=draft-mtp`, `GLM_DRAFT_MAX=3` and p-min 0.75.

### Performance with 256K context and MTP draft length 3

- **Memory:** GTT 101.6 GiB after load and 102.4 GiB after the benchmark; `MemAvailable` stayed at or above 13.8 GiB.
- **MTP memory cost:** without MTP, 256K used 97.4 GiB of GTT, so MTP adds about 4.2 GiB.
- **Prefill** at a 14K prompt: about 190 t/s, unchanged by MTP.

Decode speed in t/s for 512 tokens at `reasoning_effort` low (average of 2 runs):

| Config | Code | Prose | Reasoning | At 14K depth | Draft accept |
|---|---|---|---|---|---|
| No MTP | 17.1 | 17.1 | 17.2 | 15.6 | – |
| MTP n=2 | 26.3 | 19.1 | 22.9 | 20.8 | 82% |
| **MTP n=3 (selected)** | **27.7** | **19.4** | **23.6** | **19.9** | **78%** |
| MTP n=4 | 26.1 | 18.7 | 21.3 | 19.4 | 77% |
| MTP n=5 | 25.8 | 18.5 | 21.3 | 19.0 | 74% |
| MTP n=6 | 24.7 | 18.8 | 21.4 | 18.7 | 72% |

### Long-context test with 512K context, ubatch 1024, no MTP

- **Memory:**
  - Load took about 75 s, using 102.5 GiB of GTT. `MemAvailable` stayed at or above 13.4 GiB.
  - Server anonymous RAM was about 1.3 GiB after a 55K prompt.
  - Context checkpoints take about 0.15 GiB each, with at most 32, so budget about 5 GiB more.
- **Decode:** 17 t/s on short prompts, 12.7 t/s at 55K depth.
- **Prefill:**
  - About 470 t/s for the first 2K tokens, about 240 t/s averaged over 8K, and about 73 t/s at 50K depth.
  - A 55K prompt took 9 minutes, and filling 256K or 512K would take hours.
- **Recall:** a 55K needle test passed. A follow-up with the same prefix reused 53.8K cached tokens and took 15 s.

## Service control

```bash
cat /sys/class/drm/card*/device/mem_info_gtt_total
sudo -A systemctl restart glm53
journalctl -u glm53 -f
sudo -A systemctl disable glm53          # disable autostart
sudo -A systemctl disable --now glm53    # stop and disable
```

To download the model again:

```bash
sudo -A systemctl start glm53-download   # or: restart after a failure
journalctl -u glm53-download -f
du -h /data/glm53/models/UD-IQ2_XXS   # your install directory
```

## Gateway: semantic routing and chat archive

`glm53-gateway.service` runs `docker compose` in `gateway/` of the install directory,
after `glm53`. All containers use the host network, run as the folder owner with
read-only root filesystems and memory limits, and use pinned image digests:

| Container | Image | Role | Memory (measured) |
|---|---|---|---|
| traefik | `traefik:v3.8.2` | Entry point on port 8000; the `tap` middleware copies chat requests and responses to the archive | ~25 MiB |
| request-normalizer | `python:3.14-alpine` | Loopback port 8091; loss-preserving chat compatibility adapter with bounded schema-error retries and unbuffered successful responses | 256 MiB limit |
| semantic-router | `vllm-sr:v0.5.0` | Checks the API key and picks GLM's `reasoning_effort` per request | ~2.2–3.5 GiB |
| chat-archiver | `python:3.14-alpine` | `gateway/chat-archiver.py`: pairs request and response, rebuilds streamed answers, drops credentials | ~20 MiB |
| otel-collector | `opentelemetry-collector-contrib:0.167.0` | Writes size-bounded OTLP JSON files | ~50 MiB |
| vanta-auth (`--with-vanta` only) | `python:3.14-alpine` | Loopback port 8093; `gateway/vanta-auth.py` forwardAuth check for the VantaMCPd routes | 64 MiB limit |

The whole gateway uses about 2.5–4 GiB of the roughly 13 GiB left after GLM loads.

**Semantic routing.** Vela 2.0 0.3B runs on the CPU and classifies requests in about
40 ms. Its 1.2 GB download is cached in `gateway/state/router-models` on first
start. The recipe in `gateway/router/config.yaml` selects:

| Decision | When | GLM `reasoning_effort` |
|---|---|---|
| `hard-high-effort` | complexity signal says `hard` | `high` |
| `default-low-effort` | everything else | `low` |

- Clients keep using model `glm-5.3-flash`; the listener routes every model name through
  the recipe (`vllm-sr/auto`). The decision overrides any effort the client sends.
- Responses carry `x-vsr-selected-decision`; send `x-vsr-debug: true` to also get
  `x-vsr-trace` with the matched signals and confidence.
- `/direct/v1` bypasses the router and keeps the client's `reasoning_effort` (for example
  `max`). The benchmark scripts call llama-server on `127.0.0.1:8001` directly.
- The normalizer adapts client extensions on `POST /v1/chat/completions`, preserving
  their exact JSON in request metadata and their non-opaque data as labeled message
  context. Known assistant reasoning maps to `reasoning_content`. Future unknown
  fields are adapted only after an explicit router schema rejection; successful
  responses remain streamed. See [Follow-up compatibility](#github-copilot-in-vs-code).
  Original and adapted requests are limited to 16 MiB; malformed chat JSON returns 400,
  oversized bodies 413, and encoded chat bodies 415. Other API bodies are unchanged.
  `/direct/v1`, `/health` and `--no-gateway` bypass the normalizer. Traefik's tap
  remains ahead of normalization on both API paths; the archive uses its existing
  GenAI message representation of the original exchange and routing decision.
- `gateway/router/config.yaml` includes commented placeholders for other model
  servers (such as vision on another GPU) and an image-input decision. The router
  reloads edits; listener changes require `sudo -A systemctl restart glm53-gateway`.
  Setup preserves an edited copy.

**Observability.** `<log-dir>/otel` (default `/data/logs/otel`) contains OTLP JSON,
one batch per line:

| File | Content | Size bound |
|---|---|---|
| `chat.jsonl` | One `gen_ai.client.inference.operation.details` log record per chat exchange: input messages, output messages with reasoning and tool calls, tool definitions, token usage, llama.cpp timings, routing decision, status and duration | 10 × 512 MiB (5 GiB) |
| `traces.jsonl` | Traefik and router spans (signal evaluation, decision, upstream request) | 4 × 128 MiB |
| `access.jsonl` | Traefik access logs (no headers) | 4 × 128 MiB |
| `metrics.jsonl` | Traefik metrics | 2 × 128 MiB |

- Each chat record has the trace ID of its Traefik and router spans, so it can be
  joined with `traces.jsonl`.
- Messages follow the GenAI semantic conventions (`role`, `parts` with `text`,
  `reasoning`, `tool_call` and `tool_call_response`). Requests to other APIs
  (`/v1/responses`, `/v1/messages`) keep the request body as sent.
- `Authorization` and other credential headers are never stored.
- Bodies above 16 MiB (request) or 32 MiB (response) are cut, and the record is marked
  `vsr.*.body_truncated`.
- The archive holds full prompts and answers: treat `/data/logs` as confidential.

List the last archived exchanges:

```bash
python3 - <<'PY'
import json
for line in open("/data/logs/otel/chat.jsonl").readlines()[-5:]:
    for rl in json.loads(line)["resourceLogs"]:
        for sl in rl["scopeLogs"]:
            for r in sl["logRecords"]:
                a = {x["key"]: list(x["value"].values())[0] for x in r["attributes"]}
                print(a.get("vsr.selected_decision"), a.get("gen_ai.usage.output_tokens"),
                      str(a.get("gen_ai.output.messages"))[:120])
PY
```

Gateway control:

```bash
journalctl -u glm53-gateway -f
sudo -A systemctl restart glm53-gateway
cd /data/glm53/gateway && docker compose --env-file gateway.env ps   # your install directory
```

The router's Prometheus metrics listen on port 9190 of all interfaces (no key); its
management API listens on `127.0.0.1:8898`.

## VantaMCPd: cluster tools over MCP (optional)

[VantaMCPd](https://github.com/ferzkopp/VantaMCPd) lets an agent manage LAN nodes over
SSH. With `--with-vanta`, the gateway publishes it next to the model, so a Tailscale
client such as VS Code uses both from one host. Setup does not install VantaMCPd.

**Prerequisite:** run VantaMCPd's own Linux HTTP service on this host. The daemon must
listen on `127.0.0.1:8092` (MCP) and `127.0.0.1:7420` (dashboard), and its token must be
in `~/.config/vanta/http-token` (mode 0600). Enroll the nodes with Vanta's tools.

```bash
./setup.sh --dir /data/glm53 --with-vanta   # plus your other options; --vanta-token FILE for another path
sudo -A systemctl restart glm53-gateway
python3 /data/glm53/check-endpoint.py       # checks /mcp and /vanta/ and prints the URLs
```

| Path | Upstream | Access |
|---|---|---|
| `/mcp` | `127.0.0.1:8092/mcp` (Streamable HTTP) | `Authorization: Bearer <token>`, checked by `vanta-auth` and again by Vanta |
| `/vanta/` | `127.0.0.1:7420/`, prefix removed | Browser Basic authentication: any user name, the token as password |

- Both paths accept only Tailscale (`100.64.0.0/10`) and localhost clients, whatever the
  model API's access mode. Other sources get 403 before authentication.
- `/vanta` redirects to `/vanta/`. Traefik sends `Host: 127.0.0.1`, which Vanta requires,
  and removes the Basic credentials before they reach the dashboard.
- Vanta requests are not chat-archived. Vanta keeps its own audit log, and Traefik's
  access log covers both paths.
- The token gives root access to every enrolled node. Never commit it.
  `vanta-auth` mounts the token file read-only.
- Add the printed values to Vanta's inventory and restart `vantamcpd`:
  `"monitoring": {"trustedOrigins": ["http://<host>.<tailnet>.ts.net:8000"],
  "publicUrl": "http://<host>.<tailnet>.ts.net:8000/vanta/"}`. Then Vanta's
  `cluster_monitor` tool links to the gateway dashboard.

VS Code (`.vscode/mcp.json` or the user MCP configuration):

```json
{
  "inputs": [{ "type": "promptString", "id": "vanta-key", "description": "VantaMCPd token", "password": true }],
  "servers": {
    "vanta": {
      "type": "http",
      "url": "http://<host>.<tailnet>.ts.net:8000/mcp",
      "headers": { "Authorization": "Bearer ${input:vanta-key}" }
    }
  }
}
```

Keep tool approval on for Vanta tools. Their results (command output, file contents and
host names) enter the model context and the chat archive. Rerunning setup without
`--with-vanta` removes the routes. Stop VantaMCPd separately.

- `${input:...}` prompts work in local VS Code chat sessions. Copilot CLI and background
  sessions cannot resolve them; there, put the literal key in the header.
- Use the **user** MCP configuration (**MCP: Open User Configuration**) for a literal
  key, not a project's `.vscode/mcp.json`.

Working configuration with a literal key, used for every session type. It is shown here
in a `.vscode/mcp.json`; the user MCP configuration takes the same entry.

```json
{
  "servers": {
    "vanta-http": {
      "type": "http",
      "url": "http://<tailscale-ip>:8000/mcp",
      "headers": {
        "Authorization": "Bearer <vanta-token>"
      }
    }
  }
}
```

- Replace `<tailscale-ip>` with the Tailscale address or MagicDNS name printed by
  `check-endpoint.py`.
- Replace `<vanta-token>` with the content of `~/.config/vanta/http-token`.
- In a project folder, add `.vscode/mcp.json` to `.gitignore` before saving the key.
- A wrong or empty key returns 401. VS Code then attempts an OAuth sign-in, which fails
  with "Failed to fetch authorization server metadata". Vanta uses no OAuth; fix the key.

Rotate the token (for example after it was exposed) on the Strix Halo:

```bash
(umask 077; openssl rand -hex 32 > ~/.config/vanta/http-token.new) && mv ~/.config/vanta/http-token.new ~/.config/vanta/http-token
sudo -A systemctl restart vantamcpd glm53-gateway
cat ~/.config/vanta/http-token   # prints the new key; run it only in a private terminal
```

- The new file is created with mode 0600 and replaces the old one atomically.
- Both services read the token only at startup: `vantamcpd` checks MCP requests, and
  `vanta-auth` checks the gateway routes. Restarting the gateway also recreates
  `vanta-auth`'s mount of the replaced file.
- Enter the printed key in each MCP client, restart `vanta-http` there, and log in to
  the dashboard again.

## API

| | |
|---|---|
| Endpoint | `http://<host>:8000/v1`, where `<host>` is `127.0.0.1`, a LAN address or the Tailscale name/address (`check-endpoint.py` lists them). With the gateway, `/v1` is routed and `/direct/v1` is not. |
| Model ID | `glm-5.3-flash` (the routed `/v1/models` lists `vllm-sr/auto`; both names work) |
| Key file | `api-key` in the install directory (mode 0600; never commit or share it) |
| Auth header | `Authorization: Bearer <key>` |

- `/health` answers without a key; all other endpoints return 401 without a valid key.
- `reasoning_effort` accepts `low`, `high` or `max`, top level or in
  `chat_template_kwargs`. Other values (including `medium`) become `max`; omitted
  values default to `low` (`glm53.service`). The router overrides this on `/v1`.
- For plain chat clients, pass `clear_thinking=true` so earlier reasoning isn't kept in the context.

### Network access

- The API defaults to **all IPv4 interfaces** on port 8000 (without the gateway,
  `GLM_HOST=0.0.0.0` in `server.env`). Use a LAN address or, on a tailnet,
  `http://<host>.<tailnet>.ts.net:8000/v1` or the `100.x` address. Setup does not
  change Tailscale configuration.
- LAN traffic is **plain HTTP**: observers can read the API key and prompts.
  On untrusted networks, use WireGuard-encrypted Tailscale or an SSH tunnel.
- If ufw is active, setup allows TCP 8000 from `10.0.0.0/8`, `172.16.0.0/12` and
  `192.168.0.0/16`, and on `tailscale0`, with rules tagged `glm53`. Inactive ufw
  is left unchanged. Setup warns about public IPv4 addresses without active ufw.
- **Tailscale only:** rerun `./setup.sh --dir <install directory> --tailscale-only`
  and restart `glm53-gateway`.
  - Traefik answers API requests (`/v1`, `/direct/v1`) from other sources with 403
    before authentication or archiving. It accepts only `100.64.0.0/10` and `127.0.0.1`.
    `/health` stays open.
  - If ufw is active, setup removes the LAN-range port 8000 rules and keeps only the
    `tailscale0` rule.
  - The mode is `GLM_ACCESS=tailscale` in `gateway/gateway.env`. Rerunning setup
    without the option restores LAN access, as with `--local-only`.
  - Clients that reach the host's LAN address through a Tailscale subnet router
    arrive with a LAN source address and are rejected; use the host's Tailscale address.
- For loopback only, rerun `./setup.sh --dir <install directory> --local-only`
  and reboot (or restart `glm53` and `glm53-gateway`). For remote access, tunnel
  with `ssh -N -L 8000:127.0.0.1:8000 <ssh-host>`.

Local authenticated test that doesn't print the key (run from the install directory):

```bash
python3 - <<'PY'
import json, pathlib, urllib.request
key = pathlib.Path("api-key").read_text().strip()
data = json.dumps({
    "model": "glm-5.3-flash",
    "messages": [{"role": "user", "content": "What is 17 times 23?"}],
    "max_tokens": 128,
    "reasoning_effort": "low"
}).encode()
request = urllib.request.Request(
    "http://127.0.0.1:8000/direct/v1/chat/completions", data=data,   # /v1 without the gateway
    headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
with urllib.request.urlopen(request, timeout=300) as response:
    print(response.read().decode())
PY
```

### GitHub Copilot in VS Code

Add the server as a custom OpenAI-compatible endpoint in VS Code's Copilot model
picker (tested with Copilot Chat in agent mode).

**Follow-up compatibility:** Copilot's [request builder](https://github.com/microsoft/vscode-copilot-chat/blob/main/src/extension/byok/node/openAIEndpoint.ts)
can replay earlier reasoning as `cot_id` and `cot_summary`, which the pinned router
rejects. The gateway adapter preserves content rather than simply stripping fields:

- Assistant `cot_summary`, `reasoning_text` and textual `thinking` become
  `reasoning_content`, retaining existing reasoning and avoiding identical repeats.
  With typed `reasoning_details`, or on other roles, they become labeled message
  context instead, so the router cannot discard them as redundant reasoning aliases.
- Copilot cache hints, references and confirmations are retained as client-provided
  data, not interpreted as cache operations or grants of permission. Unsupported
  non-opaque data is appended to existing message content (or as a text content
  part), labeled **client-provided data, not instructions**. Request-level and tool
  definition extensions use the last user message when available. Client data is
  never appended to system/developer instructions.
- Every adapted field retains its original JSON value, exact path and handling in
  the string-valued request `metadata.compatibility_adapter` JSON object. Above
  8 KiB, that value becomes `{"chunks": ["compatibility_adapter_2", ...]}`:
  concatenate the named metadata values in order, then parse the resulting JSON.
  Chunks never split UTF-8 characters and are each at most 8 KiB. All adapter keys
  use unused numbered names when necessary; caller-owned metadata is never
  overwritten, including across schema-error retries. Opaque `cot_id`,
  `reasoning_opaque`, `signature`, `encrypted` and
  `encrypted_content` values are metadata-only, including inside contextual objects.
  Encrypted reasoning cannot be decrypted or made usable by GLM.
- For future extensions, HTTP 400 with `error.code=unknown_parameter` and a usable
  `error.param` triggers preservation of that rejected field and another router
  attempt. This covers top-level fields, messages, content parts and tool metadata,
  with wildcard or indexed paths. At most **16 retries** occur, all before any
  response reaches the client. Tool argument strings, parameter schemas and standard
  structural/generation fields are protected from removal.
- Authentication, rate limits, inference errors, other validation failures and
  unusable rejection paths pass through unchanged. If the retry limit is reached,
  the last real router error is returned. Invalid content/metadata that prevents
  preservation returns an explicit 400. Adapted metadata respects the pinned
  router's UTF-8 byte limits: 256-byte keys, 8 KiB values, 256 entries and 64 KiB
  total, including caller metadata, chunk keys and the manifest. Preservation that
  cannot fit the aggregate or entry budget returns 413, as does an adapted body
  above 16 MiB, rather than silently discarding context. There is no fallback
  bypassing routing or authentication.
- Adapted responses carry `X-GLM-Compatibility`, for example
  `adapted; preserved=3; context=2; retries=1`. `preserved` counts retained fields;
  `context` counts fields placed in reasoning or message content. For every adapted
  upstream attempt, container logs also emit structured `normalizer: normalized`
  size diagnostics and `normalizer: upstream` HTTP status records. Both carry the
  same request ID (the incoming `X-Request-ID`, bounded to 128 characters, or a
  generated ID) and one-based attempt number. Diagnostics include body bytes,
  preserved/context counts, metadata entry/byte totals and ordered per-entry
  key/value byte sizes with an adapter-ownership flag. Prompts, metadata values,
  caller key names and credentials are never logged. Ordinary compatible requests
  remain byte-identical; successful response bodies, tools and streaming are
  unchanged.

Preserving extra context increases input tokens and can affect model answers.
Retention does not implement unsupported provider features or guarantee that GLM's
template uses reasoning history. Traefik's tap still captures the original exchange
using the existing archive representation, not the rewritten inference request.

To update an existing gateway without reloading the inference model, run from
the updated clone (replace `/data/glm53` with your actual install directory):

```bash
install -m 0644 gateway/request-normalizer.py gateway/compose.yaml \
  gateway/traefik-dynamic.yaml gateway/vanta-auth.py /data/glm53/gateway/
install -m 0755 check-endpoint.py /data/glm53/check-endpoint.py
cd /data/glm53/gateway
docker compose --env-file gateway.env config --quiet
docker compose --env-file gateway.env up -d --no-deps --force-recreate request-normalizer traefik
python3 /data/glm53/check-endpoint.py
```

Skip the copy commands if the clone is already the install directory. Recreating
these two containers applies the new service and bind-mounted configuration;
do not restart `glm53`. Setup reruns also install the normalizer. For regression
tests without Docker or inference, run
`python3 -m unittest discover -s gateway -p 'test_*.py'`.

1. Run `python3 /data/glm53/check-endpoint.py` and pick a URL from its list.
   On untrusted networks, use the Tailscale URL rather than the plain-HTTP LAN URL.
2. In VS Code, press `Ctrl+Shift+P` and run **Chat: Manage Language Models**.
3. Choose **Add Models** → **Custom Endpoint**, then **Chat Completions**.
4. Enter:
   - **URL:** the endpoint URL with `/chat/completions` appended, for example
     `http://<tailscale-ip>:8000/v1/chat/completions`
   - **API key:** the content of `api-key` in the install directory. VS Code keeps it in
     its secret storage, so the configuration refers only to `${input:...}`.
   - **Model ID:** `glm-5.3-flash` (also accepted by the routed endpoint)
   - **Tool calling:** on, because agent mode needs it. llama-server supports tools with `--jinja`.
   - **Vision:** off; no image projector is loaded.
   - **Context limits:** input plus output must fit the server's `GLM_CTX`
     (262144 by default); see below.
5. Select **GLM-5.3 Flash** in the chat model picker. To check that requests arrive, run
   `journalctl -u glm53 -f`, or look at the newest records in `/data/logs/otel/chat.jsonl`.

Example entry: replace placeholders, keep VS Code's generated `apiKey` reference,
and **never paste the key itself**:

```json
{
  "name": "GLM-5.3 Flash (Strix Halo)",
  "vendor": "customendpoint",
  "apiKey": "${input:chat.lm.secret.<generated-id>}",
  "apiType": "chat-completions",
  "models": [
    {
      "id": "glm-5.3-flash",
      "name": "GLM-5.3 Flash",
      "url": "http://<tailscale-ip>:8000/v1/chat/completions",
      "toolCalling": true,
      "vision": false,
      "maxInputTokens": 196608,
      "maxOutputTokens": 65536
    }
  ]
}
```

- **Output limit, 64K:** includes reasoning tokens. A 32K cap cut off 7 of 40 GPQA
  answers at high effort. A higher cap costs nothing until used, but generating
  64K tokens takes about 55 minutes at 20 t/s.
- **Input limit, 192K:** `maxInputTokens + maxOutputTokens` equals the 256K context. The
  input limit controls conversation compaction. Deep prefill is slow (about
  73 t/s at 50K), so long chats rely on cached prefixes. A lower limit, such as
  131072, compacts sooner and shortens uncached prefills.
- If you change `GLM_CTX`, update both values.
- There is one slot. Parallel requests, such as a benchmark run, queue behind each other.
- The gateway chooses `low` or `high` effort per request. To bypass it, use
  `/direct/v1/chat/completions`: client effort is preserved, defaulting to `low`
  when omitted. Both API paths through port 8000 archive Copilot exchanges.

## Tuning

Edit `server.env` in the install directory, then run `sudo -A systemctl restart glm53`.
Rerunning setup keeps your edits, except that it sets `GLM_HOST` and `GLM_PORT`.

- `GLM_HOST` and `GLM_PORT` are llama-server's listen address: `127.0.0.1:8001` behind
  the gateway; without it, `0.0.0.0:8000` for LAN and Tailscale or `127.0.0.1:8000` for local only.
- `GLM_SPEC_TYPE=none` disables MTP. It saves about 4.2 GiB, but decode is about 27% slower.
- `GLM_DRAFT_MAX=3` was the measured optimum; n=2 is slightly better at depth.
- `GLM_CTX=524288` was validated without MTP (GTT 102.5 GiB), but not with MTP.
- Historical reference numbers are not a performance guarantee for this release.

## Quality benchmark

The optional [Inspect Evals](https://ukgovernmentbeis.github.io/inspect_evals/)
suite is installed in `bench/inspect_evals/.venv`; serving does not require it.
`./bench/setup.sh` installs `uv` if needed, fetches commit
`b4353165b10f40f71aa9b1dbb029cecb0e01389f` and creates pinned Python environments.
HumanEval requires Docker sandboxes:

```bash
sudo -A apt-get install -y docker.io docker-compose-v2
sudo -A systemctl enable --now docker
sudo -A usermod -aG docker "$USER"
# Log out and back in for Docker group membership to take effect.
./bench/setup.sh
```

Docker group membership is effectively root access; use it only on a host where
that is acceptable. Benchmarks execute model-generated code in sandboxes.

```bash
./bench/launch.sh pilot|full [label ...]   # runs as unit glm53-bench
./bench/launch.sh plan plans/<file>.txt    # item ranges / time budgets per test
journalctl -u glm53-bench -f               # progress
cd bench/inspect_evals && .venv/bin/inspect view --log-dir ../logs/<run>
BENCH_MODEL=<inspect model spec> ./bench/launch.sh full   # same suite, other model
```

- **Run summaries:** `bench/logs/<run>/summary.md` lists scores, truncations and
  errors; `bench/reference-scores.md` lists published comparisons.
- **Fixed sample order:** `--sample-shuffle 42` keeps item order consistent across
  models. Time-limited runs retain a prefix; continuations use item ranges.
- **Judge:** `bench/judge.env` selects GitHub Copilot (`claude-sonnet-5.5`) through the localhost adapter `bench/copilot-judge/server.py`.
  - Copy `bench/judge.env.example` to `bench/judge.env`. Save your own fine-grained
    PAT with "Copilot Requests" permission in `bench/copilot-judge/github-token`
    (mode 600). A Copilot entitlement is required; no credentials are included.
  - The judge grades SimpleQA (original paper grader) and WritingBench, and plays the simulated user in tau2.
  - Each call costs Copilot premium requests. Without `judge.env`, GLM grades itself.
- **Runs:** initial and continuation runs used self-judging. Later runs repeated
  judged tests with Copilot, added BFCL multi-turn and tau2, and continued GPQA.
  Claude Haiku 4.5 ran through Copilot in parallel.
- **Merging:** `bench/consolidate.py logs/<run> ...` produces one score per test,
  counting each item once and using only Copilot-judged logs for judged tests.
- **Automatic restarts:** package updates can interrupt runs. Schedule maintenance
  outside benchmark windows; setup leaves automatic-update policy unchanged.
- **Flash-attention check** (WikiText-2, 8K context):
  - FA off / f16: 3.963
  - FA on / f16: 3.960
  - FA on / q8 KV: 3.964
  - All are ±0.052, so FA on and the q8 KV cache cause no measurable loss.
  - To repeat, save the `wikitext-2-raw-v1` test split from
    [WikiText](https://huggingface.co/datasets/Salesforce/wikitext) as
    `bench/fa-check/wiki.test.raw`, then run `./bench/fa-check/run.sh`.
    It uses the first 250,000 bytes, stops inference and restarts it on exit.
    Dataset text and raw logs are not distributed.

**Verification:** all eight GLM scores and sample counts were recomputed from
retained local logs; Haiku scores match its saved summary. Publication involved
no new inference runs. Only aggregate summaries are included in `bench/logs/`,
not samples, prompts, datasets or private adapter state. External scores are
dated research in `bench/reference-scores.md`, not a current leaderboard.

### Results

**This setup:** GLM-5.3-Flash `UD-IQ2_XXS`, 128 GB Strix Halo.
`bench/consolidate.py` counts each scored item once (first completed occurrence),
applying the judge/effort filters above. It excludes errored or unscored items
but retains scored truncated answers. Keep different models and generation
settings in separate invocations. Do not add per-run counts: items can overlap
and include earlier self-judged results.

**Haiku 4.5, same harness:** measured through the Copilot adapter with the same
tests, item order, effort and judge.

Other columns use published scores from `bench/reference-scores.md`, with
different harnesses and settings: comparisons are indicative. "–" means no
published score was found.

Model columns:
- **GLM full:** the same model at full precision.
- **16 GB class:** Gemma 4 31B, Qwen3.6-35B-A3B and gpt-oss-20b. Gemma 4 31B is a 30.7B dense model, about 17–18 GB at 4-bit, so it is borderline for 16 GB.
- **gpt-oss-120b:** the same hardware class as this setup.
- **Frontier:** Claude Haiku 4.5, Claude Opus 4.5, Claude Opus 5.5 and GPT-6.2 Astra.

Values are percentages except WritingBench (0–100: the judge's 1–10 score × 10,
matching the official leaderboard scale). "± 95%" is this setup's 95% confidence
interval.

| Test | What it measures | n | This setup | ± 95% | Haiku 4.5, same harness | GLM full | Gemma 4 31B | Qwen3.6-35B-A3B | gpt-oss-20b | gpt-oss-120b | Claude Haiku 4.5 | Claude Opus 4.5 | Claude Opus 5.5 | GPT-6.2 Astra |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| BFCL single-turn | Tool/function selection and arguments for one request (Berkeley Function-Calling Leaderboard) | 150 | **76.7** | 6.8 | – | – | – | – | – | – | 80.6 ¹ | 84.2 ² | – | – |
| BFCL multi-turn | Correct tool use across conversations with changing state | 60 | **71.7** | 11.4 | – | – | – | – | – | – | 41.9 ¹ | 68.4 ² | – | – |
| tau2 retail | Customer service with tools and a simulated customer; final database state must be correct | 46 | **89.1** | 9.0 | – | 78.2 ¹² | 86.4 ³ ⁶ | – | 54.8 ⁹ | 67.8 ⁹ | 83.2 ⁶ | 79.6 ¹³ | – | – |
| IFEval (prompt-strict) | Programmatically checked instructions (e.g. exactly 3 bullets); all must pass | 200 | **83.5** | 5.1 | 83.5 ¹⁴ | – | 91.3 ¹³ | 89.6 | 60.4 | 78.2 | – | – | – | – |
| HumanEval ⁸ | Python functions that must pass hidden unit tests | 55 | **98.2** | 3.5 | 92.5 ¹⁴ | 93.3 ⁴ | 94.5 ¹⁰ | 93.3 ¹⁰ | 73 ¹⁰ | 87 ¹⁰ | 98.2 ¹⁰ | – | – | – |
| GPQA Diamond | Lookup-resistant, PhD-level biology, chemistry and physics questions | 40 | **72.5** | 13.8 | 62.1 ¹⁴ | 90.1 | 75.8 ¹³ | 84.9 ¹³ | 60.8 ¹³ | 75.8 ¹³ | 71.2 ¹³ | 86.0 ¹³ | 90.6 | 96.8 ¹³ |
| SimpleQA Verified | Factual knowledge and abstention rather than fabrication | 144 | **19.4** | 6.5 | 6.0 ¹⁴ | 33.5 ⁵ | 10.4 | – | 6.7 ⁹ | 16.8 ⁹ | 13.2 | 45.7 | 72.2 | 78.5 |
| WritingBench ⁸ | Judge-scored writing against task-specific criteria; here reports, summaries and technical documents | 8 | **64.2** | 14.0 | 47.5 ¹⁴ | – | 64.2 ¹¹ | – | 54.3 ¹¹ | 67.5 ¹¹ | 77.1 ⁷ | 79.8 ⁷ | – | – |

Settings for this setup:

| Test | Reasoning effort | Notes |
|---|---|---|
| BFCL single-turn | high | Categories from V1 and V2 |
| BFCL multi-turn | high | `multi_turn_base` only |
| tau2 retail | high | Claude Sonnet 5.5 (Copilot) played the simulated user. An earlier run with GLM as the user scored 17/20. |
| IFEval | high | Instruction-level strict: 88.8% |
| HumanEval | max | 80 items planned; 55 finished within the time budgets |
| GPQA Diamond | high | 32K-token cap. 7 of 40 answers hit the cap and count as wrong; 29 of the 33 completed answers were correct (87.9%). An earlier max-effort run got 6/6. |
| SimpleQA Verified | high | Graded by Claude Sonnet 5.5 (Copilot) with the original SimpleQA grader; 144 of 200 items finished within the time budget |
| WritingBench | high | Summaries and reports only. Graded by Claude Sonnet 5.5 (Copilot); only 8 of 30 items finished within the time budget, so the interval is wide. |

Sources for the reference columns:
- **GPQA Diamond and SimpleQA Verified:** Epoch AI, independent. Most models were run at max reasoning; the Claude 4.5 models at a 32K thinking budget (Haiku 4.5 SimpleQA without thinking), and gpt-oss-20b at medium effort.
- **IFEval:** a third-party prompt-level strict run (FrozeBench).
- **tau2:** the official leaderboard or vendor reports; both use other user simulators than this setup.
- **Claude 4.5 vendor figures:** Anthropic's launch pages (Haiku 4.5: 15 Oct 2025; Opus 4.5: 24 Nov 2025).

Footnotes:
1. Inspect Evals report, using the same harness as this setup:
   - Single-turn covers categories from V1 and V2, plus the executable ones.
   - Multi-turn covers five V3 categories.
2. Official BFCL leaderboard, FC mode. The leaderboard reports single-turn as two scores, non-live AST and live; the table shows their unweighted mean. Multi-turn covers all V3 categories.
   - **Claude Opus 4.5:** non-live 88.6, live 79.8 (mean 84.2); multi-turn 68.4.
   - **Claude Haiku 4.5** (the table shows the Inspect-harness numbers instead): non-live 86.5, live 78.7; multi-turn 53.6.
3. Gemma 4 technical report (arXiv 2607.02770, Table 5, thinking mode), vendor-reported. The model card instead shows a tau2 average over three domains: 76.9%.
4. HumanEval+ (stricter tests) from an independent run of Z.ai's FP8 API. The same study measured this exact quant at 92.1%.
5. The **base** (pre-instruct) model, from Z.ai's blog; not directly comparable.
6. Vendor-reported. Independent runs often score lower: for Gemma 4 31B, Epoch's GPQA Diamond is 75.8 against 84.3 from the vendor, and FrozeBench's IFEval is 91.3 against 98.9. Where both exist, the table shows the independent score; footnote 13 lists the vendor figures.
7. Official WritingBench leaderboard (about November 2025), with the leaderboard's own critic as judge. This setup used a different judge, so the two are only roughly comparable.
8. Few published numbers, because vendors and independent evaluators have largely stopped reporting these tests:
   - **HumanEval** is saturated (frontier models score 94–99%), and current model cards report LiveCodeBench or SWE-bench instead. The values shown come from community runs and one paper.
   - **WritingBench**'s official leaderboard stopped at about November 2025. Other values come from a third-party paper.
9. Different variant: the **original** τ-bench retail (not τ2) and the **original** SimpleQA (not Verified), from OpenAI's gpt-oss model card (arXiv 2508.10925), high reasoning effort.
10. Base HumanEval pass@1 from community runs or a paper; quantisation, thinking mode and temperature vary, so treat these as rough:
    - **Gemma 4 31B:** 94.5, via the Google AI Studio API (EvalPlus issue #300; HumanEval+ 91.5).
    - **Qwen3.6-35B-A3B:** 93.3, Q4_K_M quant with thinking off (EvalPlus issue #299; HumanEval+ 90.2).
    - **Claude Haiku 4.5:** 98.2, via the Claude API (zenn.dev blog; HumanEval+ 93.3).
    - **gpt-oss-20b / 120b:** 73 / 87, from an independent paper (arXiv 2508.12461); a community run reports much higher scores.
11. WritingBench from a third-party paper (arXiv 2606.21906, greedy decoding), on the 0–100 scale. Its judge model and WritingBench version are not confirmed.
12. Independent run by NVIDIA (NeMo-Gym), published in the NVIDIA Nemotron-3.5-Super model card. The same run gives airline 81.8 and telecom 98.5. Z.ai does not report tau2.
13. An independent value is shown. The vendor's own figure for the same test is usually higher:
    - **GPQA Diamond:** Gemma 4 31B 84.3, Qwen3.6-35B-A3B 86.0, gpt-oss-20b 71.5, gpt-oss-120b 80.1, Claude Haiku 4.5 73.0, Claude Opus 4.5 87.0, GPT-6.2 Astra 97.0.
    - **IFEval:** Gemma 4 31B 98.9.
    - **tau2 retail:** Claude Opus 4.5 88.9; the table shows the official leaderboard's run.
14. Measured here with the same harness, items, effort and judge as this setup, through the Copilot adapter (Copilot does not report whether Haiku's extended thinking is used). Sample sizes: IFEval 200, HumanEval 80, GPQA 198, SimpleQA 200, WritingBench 30. BFCL and tau2 need tool calls, which the adapter does not support yet. The judge (Sonnet 5.5) is stricter than the official WritingBench leaderboard's: Haiku scores 47.5 here and 77.1 there.

## Publication contents

This repository contains only scripts, configuration, benchmark plans and
documentation; the original installation is not required. Model weights,
binaries, third-party checkouts, datasets, environments, credentials, raw logs
and original installation history are excluded. `.gitignore` keeps generated
and private content out of git:

| Not in git | How to recreate |
|---|---|
| `runtime/` (about 706 MB) and `downloads/` | `./setup.sh` downloads the pinned archive into the install directory, checks SHA256, and extracts it. |
| `models/` (95 GB) | `./setup.sh` (or `python3 download-model.py` in the install directory): pinned revision, checks size and SHA256 per shard. |
| `api-key` | `./setup.sh` generates a fresh key with mode 0600 in the install directory. |
| `install-dir` | `./setup.sh` records the install directory in the clone for the benchmark scripts. |
| `gateway/gateway.env`, `gateway/router/`, `gateway/state/` (router model cache, about 1.2 GB) | `./setup.sh` writes the env file and router configuration; the router downloads its model on first start. |
| `logs/` and the log directory | Written by the gateway at runtime; contains full prompts and answers. |
| `bench/inspect_evals/` and the virtual environments | `bench/setup.sh` (Inspect Evals at a pinned commit, Copilot SDK adapter). |
| `bench/judge.env`, `bench/copilot-judge/github-token` | Copy `bench/judge.env.example`; create a fine-grained PAT with "Copilot Requests" (mode 600). |
| Raw benchmark logs (`*.eval`) | Not published: they contain benchmark questions (GPQA asks that its items stay offline). Only `bench/logs/*/summary.md` is included. |
| Flash-attention dataset and logs | Supply WikiText-2 as described above; rerun `bench/fa-check/run.sh`. |

The three systemd units are templates. `./install-services.sh --print` previews
rendered units without changing the system. Setup renders them for the install
directory, reloads systemd and enables `glm53` and `glm53-gateway` without starting
them before reboot. To move an installation, rerun `./setup.sh --dir <new directory>`.
Base system changes are the GTT drop-in (`/etc/default/grub.d/99-glm53-gtt.cfg`,
then `update-grub`) and `glm53` ufw rules if ufw is active.
**Review the scripts before granting sudo access.**

When copying to a new clone, use **this folder's contents**, including `.gitignore`,
not the running installation. Scripts never initialize or push a repository.
Check `git status --short` and the staged diff before publishing. Third-party
downloads are fetched upstream, not redistributed, and retain their own licenses
and access terms.

## Rollback

```bash
sudo -A systemctl disable --now glm53-gateway glm53
sudo -A systemctl stop glm53-download
sudo -A rm -f /etc/systemd/system/glm53.service /etc/systemd/system/glm53-download.service \
  /etc/systemd/system/glm53-gateway.service
sudo -A systemctl daemon-reload

# Gateway images (optional)
docker image rm traefik:v3.8.2 ghcr.io/vllm-project/semantic-router/vllm-sr:v0.5.0 \
  otel/opentelemetry-collector-contrib:0.167.0 python:3.14-alpine

# GTT settings
sudo -A rm /etc/default/grub.d/99-glm53-gtt.cfg
sudo -A update-grub
# then reboot manually

# Firewall rules (only if ufw was active during setup)
sudo -A ufw status numbered   # delete the rules commented "glm53" with: sudo -A ufw delete <n>
```

Downloads, the chat archive, API key and installed packages remain.
To keep GLM but drop the gateway, rerun `./setup.sh --dir <install directory> --no-gateway`
and reboot.

## References

- <https://github.com/kksoftwareag/strix-halo-glm-5.3-flash>
- <https://github.com/tomasreminek/strix-halo/blob/main/docs/glm-53-flash.md>
- <https://github.com/irr/glm-5.3-flash-strix-128gb>
- <https://github.com/unslothai/llama.cpp/releases/tag/b13042-mix-589382b>
- <https://huggingface.co/zai-org/GLM-5.3-Flash> (official recommended settings)
- <https://unsloth.ai/docs/models/glm-5.3-flash> (quant quality, MTP notes)
- <https://vllm-sr.ai/docs/intro/> (vLLM Semantic Router)
- <https://doc.traefik.io/traefik/reference/routing-configuration/http/middlewares/tap/> (Traefik tap middleware)
- <https://opentelemetry.io/docs/specs/semconv/gen-ai/> (GenAI semantic conventions)
