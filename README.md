# GLM-5.3-Flash on Strix Halo

A reproducible, single-box setup that serves **GLM-5.3-Flash** (2-bit `UD-IQ2_XXS`
quant, 256K context, MTP speculative decoding) from an **AMD Strix Halo** machine with
128 GB of unified memory, as an authenticated OpenAI-compatible API for the LAN and a
Tailscale tailnet.

- **One script installs everything** (`setup.sh`): the pinned llama.cpp ROCm runtime,
  the checksummed model, GTT kernel settings, an API key and systemd services that
  start at boot.
- **Gateway** (optional, on by default): Traefik in front, the
  [vLLM Semantic Router](https://vllm-sr.ai/) choosing GLM's reasoning effort per
  request with a small CPU classifier, and an OpenTelemetry chat archive of every
  request and response, size-bounded on disk.
- **Clients**: any OpenAI-compatible client, including GitHub Copilot in VS Code
  (see [GitHub Copilot in VS Code](#github-copilot-in-vs-code)).
- **Measured**: decode about 20–28 tokens/s, and a quality benchmark suite with results
  compared against published scores (see [Quality benchmark](#quality-benchmark)).

```mermaid
flowchart LR
    subgraph clients["Clients (LAN / Tailscale)"]
        copilot["VS Code Copilot"]
        apps["OpenAI-compatible apps"]
    end

    subgraph box["Strix Halo, 128 GB unified memory"]
        subgraph gw["glm53-gateway (Docker)"]
            traefik["Traefik :8000"]
            router["vLLM Semantic Router :8899<br/>Vela 2.0 0.3B on CPU<br/>reasoning effort low / high"]
            archiver["Chat archiver"]
            otel["OpenTelemetry Collector"]
        end
        llama["glm53: llama-server :8001<br/>GLM-5.3-Flash UD-IQ2_XXS on the iGPU (ROCm)<br/>256K context, MTP"]
        logs[("/data/logs/otel<br/>chat, traces, access, metrics")]
    end

    copilot -->|"/v1 + API key"| traefik
    apps -->|"/v1 or /direct/v1"| traefik
    traefik -->|"/v1"| router
    traefik -->|"/direct/v1, /health"| llama
    router -->|"reasoning_effort"| llama
    traefik -. "tap: request + response" .-> archiver
    archiver -->|"OTLP GenAI events"| otel
    traefik -. "traces, access logs" .-> otel
    router -. traces .-> otel
    otel --> logs
```

With `--no-gateway`, llama-server listens on port 8000 directly and the Docker part is
not installed.

| | |
|---|---|
| Runtime | Unsloth `b13042-mix-589382b`, `linux-x64-rocm-gfx1151` |
| Archive SHA256 | `d5f5032b877438015d6ece84cad99c53dc62c2921bdd5d43b4498a8e95a5bc62` |
| Model | `unsloth/GLM-5.3-Flash-GGUF`, `UD-IQ2_XXS` |
| Pinned model revision | `a38483c8cd5df544f53d70fb281afe97369d5ab6` |
| Shards | 4, 101,844,951,904 bytes total; `download-model.py` checks each size and SHA256 |

## Installation

The only hardware prerequisite is an **AMD Strix Halo device with 128 GB unified
memory** (gfx1151).

Use a small BIOS UMA reservation (tested: **2 GiB**), leaving at least 120 GiB
visible to Linux. Allow **110 GiB free disk space** in the install directory for the
model, runtime and archive; setup checks this. Benchmarks need additional space in
the clone. Setup needs internet access and ordinary sudo authorization, not
passwordless sudo.

### OS prerequisites

- **Reference system:** Ubuntu Server **26.10**, x86_64, running Linux
  **7.3** (`7.3.0-15-generic`). The reported performance and host checks use this
  environment; other Ubuntu releases and kernel versions have not been validated.
- **Installation tools:** the scripts target Ubuntu 24.04 or newer with `apt`,
  `sudo`, **systemd** and **GRUB** (`update-grub`). Non-GRUB bootloaders require
  manual configuration of the GTT kernel parameters.
- **GPU support:** install a kernel and matching firmware with working Strix Halo
  `amdgpu`/KFD support. `/dev/kfd` and the AMD GPU under `/sys/class/drm/` must
  exist, along with the `render` and `video` groups. Kernel 7.3 is the reference,
  not an enforced minimum; an older kernel must provide the same working support.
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
runtime includes its ROCm libraries; no separate ROCm SDK installation is required.

### Clone, install, reboot

`git` must be available to clone; on Ubuntu install it with
`sudo -A apt-get update && sudo -A apt-get install -y git` if needed.

Run as the normal user who will own the installation, not as root. The clone can
live anywhere. `setup.sh` asks for an **install directory**: the default is
`/data/glm53` when `/data` exists, otherwise the clone itself. Use a permanent
absolute path without spaces or special characters, because the services use it.
If the directory's parent is not writable, setup creates it with sudo and makes
you its owner. The service runs as that owner.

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

Options: `--local-only` (loopback only), `--no-gateway` (llama-server serves port 8000
directly, without routing or archive, and nothing is installed with Docker) and `--log-dir DIR` (default
`/data/logs` when `/data` exists, otherwise `logs/` in the install directory).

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
   from the private LAN ranges and on `tailscale0` (see [Network access](#network-access)).
6. Writes `gateway/gateway.env` and pulls the pinned gateway images (see
   [Gateway](#gateway-semantic-routing-and-chat-archive)).
7. Installs the GTT drop-in and runs `update-grub`.
8. Downloads all four pinned model shards into `models/`. Partial files resume, and
   each shard's SHA256 is verified.
9. Installs the systemd units for the install directory and its owner and enables
   `glm53` and `glm53-gateway` at boot.
10. Summarizes what to expect after the reboot and offers to reboot.

Model download can take an hour or more depending on the connection. If it is
interrupted, rerun `./setup.sh` with the same directory to resume. Do not reboot
until setup completes. `glm53-download` is installed for manual recovery but
deliberately **not enabled at boot**, so a large download cannot block startup.

`setup.sh` can be rerun with the same directory. It refreshes the scripts and units,
preserves an existing nonempty API key, a locally edited `server.env` (except
`GLM_HOST` and `GLM_PORT`) and a locally edited router configuration, and verifies a
cached runtime archive. It skips an already verified
model revision and refuses to overwrite a conflicting GTT drop-in.
Python 3.11 or newer is required. For sudo prompts, the scripts use sudo's askpass
mechanism (`sudo -A`). Configure `SUDO_ASKPASS` for your environment, or authorize
sudo first with `sudo -v` in your terminal; setup keeps that authorization alive
during the download.

The GTT drop-in sets a **120 GiB ceiling**, not a reservation. It assumes 4 KiB
pages and requires a reboot. The inference service has a 116 GiB cgroup cap,
no swap, and runs as the folder owner with the `render` and `video` supplementary
groups. Base setup makes no sudoers changes; the gateway uses Docker (installed if
missing), and its containers run as the folder owner. Network changes are limited to
the listen addresses and, only when ufw is already active, the port 8000 rules above.

### Verify after reboot

```bash
python3 /data/glm53/check-endpoint.py   # use your install directory
```

`check-endpoint.py` checks that `glm53` (and `glm53-gateway`) is running and waits up
to 300 seconds (`--wait`) for the model to load; on the first boot with the gateway it
also waits for the router to download its decision model. It then checks that
unauthenticated requests are rejected, that the model list includes `glm-5.3-flash`,
and that a short chat completion returns the right answer. With the gateway it also
checks that the router chose a decision and that the exchange reached the chat archive.
It tests `/health` on every LAN and Tailscale address and prints all endpoint URLs:

```text
Endpoint URLs (OpenAI-compatible, model glm-5.3-flash):
  localhost                http://127.0.0.1:8000/v1
  LAN (eth0)               http://192.168.1.20:8000/v1
  Tailscale (MagicDNS)     http://<host>.<tailnet>.ts.net:8000/v1
  Tailscale                http://100.x.y.z:8000/v1
```

It exits nonzero if any check fails. Remote URLs are tested from the server
itself, so client-side firewalls or routing can still differ.

The model took about 75 seconds to load in the measured installation. Before
startup, `check-ready.py` refuses to start the service if GTT is below 110 GiB,
available RAM is below 108 GiB, or verified model files are missing. Run it manually
only while `glm53` is stopped, because the loaded model uses that memory. A refused
start exits with code 78 and does not restart in a loop. After fixing the cause, run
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

Model download, if a re-download is ever needed:

```bash
sudo -A systemctl start glm53-download   # or: restart after a failure
journalctl -u glm53-download -f
du -h /data/glm53/models/UD-IQ2_XXS   # your install directory
```

## Gateway: semantic routing and chat archive

```text
clients ──► Traefik :8000 ──tap──► chat archive ──► OTel Collector ──► /data/logs/otel/*.jsonl
              │  /v1/...        ► vLLM Semantic Router :8899 ─┐  (Vela 2.0 0.3B on CPU)
              │  /direct/v1/... ────────────────────────────── ├─► llama-server 127.0.0.1:8001
              └  /health        ─────────────────────────────── ┘
```

`glm53-gateway.service` runs `docker compose` in `gateway/` of the install directory,
after `glm53`. All containers use the host network, run as the folder owner with
read-only root filesystems and memory limits, and use pinned image digests:

| Container | Image | Role | Memory (measured) |
|---|---|---|---|
| traefik | `traefik:v3.8.2` | Entry point on port 8000; the `tap` middleware copies chat requests and responses to the archive | ~25 MiB |
| semantic-router | `vllm-sr:v0.5.0` | Checks the API key and picks GLM's `reasoning_effort` per request | ~2.2–3.5 GiB |
| chat-archiver | `python:3.14-alpine` | `gateway/chat-archiver.py`: pairs request and response, rebuilds streamed answers, drops credentials | ~20 MiB |
| otel-collector | `opentelemetry-collector-contrib:0.167.0` | Writes size-bounded OTLP JSON files | ~50 MiB |

The whole gateway uses about 2.5–4 GiB of the roughly 13 GiB left after GLM loads.

**Semantic routing.** The router's decision model, Vela 2.0 0.3B, runs on the CPU and
answers in about 40 ms. It is downloaded (1.2 GB) on the first start into
`gateway/state/router-models`. The recipe in `gateway/router/config.yaml`:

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
- The configuration contains commented placeholders for additional model servers (for
  example a vision model on another GPU) and an image-input decision. Edit
  `gateway/router/config.yaml`; the router reloads it, and listener changes need
  `sudo -A systemctl restart glm53-gateway`. Setup keeps an edited copy.

**Observability.** Files in `/data/logs/otel` (your `--log-dir`), OTLP JSON, one batch per line:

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

## API

| | |
|---|---|
| Endpoint | `http://<host>:8000/v1`, where `<host>` is `127.0.0.1`, a LAN address or the Tailscale name/address (`check-endpoint.py` lists them). With the gateway, `/v1` is routed and `/direct/v1` is not. |
| Model ID | `glm-5.3-flash` (the routed `/v1/models` lists `vllm-sr/auto`; both names work) |
| Key file | `api-key` in the install directory (mode 0600; never commit or share it) |
| Auth header | `Authorization: Bearer <key>` |

- `/health` answers without a key; all other endpoints return 401 without a valid key.
- `reasoning_effort` accepts only `low`, `high` and `max`, either top level or in
  `chat_template_kwargs`. Any other value, such as `medium`, becomes `max`. Without one,
  llama-server uses `low` (`--reasoning-effort low` in `glm53.service`). On the routed
  `/v1` path, the router's decision replaces the client's value.
- For plain chat clients, pass `clear_thinking=true` so earlier reasoning isn't kept in the context.

### Network access

- By default the API listens on **all IPv4 interfaces** (Traefik on port 8000; without the gateway, `GLM_HOST=0.0.0.0` in `server.env`). It is reachable from the LAN and, if the host is on a tailnet, at `http://<host>.<tailnet>.ts.net:8000/v1` or its `100.x` address. Tailscale configuration is not changed.
- Every API request still needs the key. LAN traffic is **plain HTTP**, so anyone on the LAN who can observe it can read the key and prompts. Use the Tailscale URL, which is WireGuard-encrypted, or an SSH tunnel on networks you do not trust.
- If ufw is active during setup, it allows TCP port 8000 from `10.0.0.0/8`, `172.16.0.0/12` and `192.168.0.0/16`, and on `tailscale0`. Rules are tagged with the comment `glm53`. If ufw is inactive, nothing is changed. Setup warns when the host has a public IPv4 address and no active ufw firewall.
- For loopback only, rerun `./setup.sh --dir <install directory> --local-only` and reboot (or restart `glm53` and `glm53-gateway`). Remote access then needs an SSH tunnel, for example `ssh -N -L 8000:127.0.0.1:8000 <ssh-host>`.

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

VS Code can add the server to the Copilot model picker as a custom
OpenAI-compatible endpoint. This was tested with Copilot Chat in agent mode.

1. Run `python3 /data/glm53/check-endpoint.py` and pick a URL from its list.
   On untrusted networks, use the Tailscale URL rather than the plain-HTTP LAN URL.
2. In VS Code, press `Ctrl+Shift+P` and run **Chat: Manage Language Models**.
3. Choose **Add Models** → **Custom Endpoint**, then **Chat Completions**.
4. Enter:
   - **URL:** the endpoint URL with `/chat/completions` appended, for example
     `http://<tailscale-ip>:8000/v1/chat/completions`
   - **API key:** the content of `api-key` in the install directory. VS Code keeps it in
     its secret storage, so the configuration refers only to `${input:...}`.
   - **Model ID:** `glm-5.3-flash`, exactly as `/v1/models` lists it
   - **Tool calling:** on, because agent mode needs it. llama-server supports tools with `--jinja`.
   - **Vision:** off; no image projector is loaded.
   - **Context limits:** input plus output must fit the server's `GLM_CTX`
     (262144 by default); see below.
5. Select **GLM-5.3 Flash** in the chat model picker. To check that requests arrive, run
   `journalctl -u glm53 -f`, or look at the newest records in `/data/logs/otel/chat.jsonl`.

The resulting entry should look like this. Replace the placeholders, keep the
`apiKey` reference that VS Code generated, and never paste the key itself:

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

- **Output limit, 64K:** reasoning tokens count against the output limit. At high effort
  GLM can think for tens of thousands of tokens: with a 32K cap, 7 of 40 GPQA answers
  were cut off. A cut-off answer is lost, while a large limit costs nothing until it is used.
  At about 20 t/s, 64K tokens is the most one answer can practically take (about 55 minutes).
- **Input limit, 192K:** `maxInputTokens + maxOutputTokens` equals the 256K context. The
  input limit decides when Copilot compacts the conversation. Prefill is slow at depth
  (about 73 t/s at 50K), so long conversations rely on the prompt cache, which reuses
  the unchanged prefix of the previous request. A lower value, such as 131072, makes
  Copilot compact sooner and keeps uncached prefills shorter.
- If you change `GLM_CTX`, update both values.
- There is one slot. Parallel requests, such as a benchmark run, queue behind each other.
- With the gateway, the router chooses the effort per request (`low`, or `high` for hard
  requests). Use the URL with `/direct/v1/chat/completions` to keep the server default
  `low` for every request. Every Copilot exchange through port 8000 is archived.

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

The optional suite uses [Inspect Evals](https://ukgovernmentbeis.github.io/inspect_evals/),
installed in `bench/inspect_evals/.venv`. It is not needed to serve the model.
Recreate it with `./bench/setup.sh`; this installs `uv` if needed, fetches Inspect
Evals at commit `b4353165b10f40f71aa9b1dbb029cecb0e01389f`, and creates the pinned
Python environments. HumanEval requires Docker sandboxes:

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

- `bench/logs/<run>/summary.md` has scores, truncations and errors for each run.
- `bench/reference-scores.md` has published scores to compare against.
- **Fixed sample order:** every test uses `--sample-shuffle 42`. Runs stopped by a time budget keep a prefix of that order, and later runs continue with item ranges, so all models are compared on the same items.
- **Judge:** `bench/judge.env` selects GitHub Copilot (`claude-sonnet-5.5`) through the localhost adapter `bench/copilot-judge/server.py`.
  - To enable it, copy `bench/judge.env.example` to `bench/judge.env` and save your own fine-grained PAT with the "Copilot Requests" permission in `bench/copilot-judge/github-token` (mode 600). A Copilot entitlement is required; no account or credential is included.
  - The judge grades SimpleQA (original paper grader) and WritingBench, and plays the simulated user in tau2.
  - Each call costs Copilot premium requests. Without `judge.env`, GLM grades itself.
- **Runs:** the initial run used self-judging, followed by continuation runs. Later runs repeated the judged tests with the Copilot judge, added BFCL multi-turn and tau2 items, and continued GPQA. Claude Haiku 4.5 ran through Copilot in parallel.
- **Merging runs:** `bench/consolidate.py logs/<run> ...` combines logs into one score per test. Each item counts once, and judged tests use only Copilot-judged logs.
- **Automatic restarts:** system package updates can restart services and interrupt long runs. Schedule maintenance outside benchmark windows. The setup does not change automatic-update policy.
- **Flash-attention check** (WikiText-2, 8K context):
  - FA off / f16: 3.963
  - FA on / f16: 3.960
  - FA on / q8 KV: 3.964
  - All are ±0.052, so FA on and the q8 KV cache cause no measurable loss.
  - To repeat, obtain the `wikitext-2-raw-v1` test split from [WikiText](https://huggingface.co/datasets/Salesforce/wikitext), save its raw text as `bench/fa-check/wiki.test.raw`, and run `./bench/fa-check/run.sh`. The script uses the first 250,000 bytes, temporarily stops inference and restarts it on exit. Dataset text and raw logs are not distributed here.

**Result verification:** the eight GLM scores and sample counts below
were recomputed from the retained local source logs before preparing this public
copy and match the table. The Haiku comparison matches its saved summary.
No new inference run was performed for publication. Only aggregate summaries are
published under `bench/logs/`; raw samples, prompts, downloaded datasets and
private adapter state are excluded. External reference scores remain the dated
research in `bench/reference-scores.md`, not a freshly refreshed leaderboard.

### Results

**This setup** is GLM-5.3-Flash `UD-IQ2_XXS` on a 128 GB Strix Halo device.
Results are merged with `bench/consolidate.py`: each scored item counts once
(the first completed occurrence wins), with the judge/effort filters described
above. Errored or unscored items are excluded; scored truncated answers remain.
The script is specific to these runs: keep different tested models and different
generation settings in separate invocations. Per-run summaries can include
overlapping items and earlier self-judged results, so do not simply add their counts.

**Haiku 4.5, same harness** is Claude Haiku 4.5 measured here through the Copilot adapter, with the same tests, item order, effort and judge.

Other columns are published scores from `bench/reference-scores.md`. They come from other harnesses and settings, so treat them as indicative; "–" means no published score was found.

Model columns:
- **GLM full:** the same model at full precision.
- **16 GB class:** Gemma 4 31B, Qwen3.6-35B-A3B and gpt-oss-20b. Gemma 4 31B is a 30.7B dense model, about 17–18 GB at 4-bit, so it is borderline for 16 GB.
- **gpt-oss-120b:** the same hardware class as this setup.
- **Frontier:** Claude Haiku 4.5, Claude Opus 4.5, Claude Opus 5.5 and GPT-6.2 Astra.

All values are percentages, except WritingBench, which is a 0–100 score. For this setup that is the judge's 1–10 score × 10, the same scale as the official leaderboard. The "± 95%" column is this setup's 95% confidence interval.

| Test | What it measures | n | This setup | ± 95% | Haiku 4.5, same harness | GLM full | Gemma 4 31B | Qwen3.6-35B-A3B | gpt-oss-20b | gpt-oss-120b | Claude Haiku 4.5 | Claude Opus 4.5 | Claude Opus 5.5 | GPT-6.2 Astra |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| BFCL single-turn | Picks the right tool or function and fills in correct arguments for one request (Berkeley Function-Calling Leaderboard) | 150 | **76.7** | 6.8 | – | – | – | – | – | – | 80.6 ¹ | 84.2 ² | – | – |
| BFCL multi-turn | Keeps using tools correctly across a multi-step conversation where earlier actions change the state | 60 | **71.7** | 11.4 | – | – | – | – | – | – | 41.9 ¹ | 68.4 ² | – | – |
| tau2 retail | Works as a customer-service agent with tools (orders, returns, exchanges) while talking to a simulated customer; passes only if the final database state is right | 46 | **89.1** | 9.0 | – | 78.2 ¹² | 86.4 ³ ⁶ | – | 54.8 ⁹ | 67.8 ⁹ | 83.2 ⁶ | 79.6 ¹³ | – | – |
| IFEval (prompt-strict) | Follows instructions a program can check, such as "exactly 3 bullet points" or "no commas"; a prompt counts only if every instruction is met | 200 | **83.5** | 5.1 | 83.5 ¹⁴ | – | 91.3 ¹³ | 89.6 | 60.4 | 78.2 | – | – | – | – |
| HumanEval ⁸ | Writes short Python functions from a description; they must pass hidden unit tests | 55 | **98.2** | 3.5 | 92.5 ¹⁴ | 93.3 ⁴ | 94.5 ¹⁰ | 93.3 ¹⁰ | 73 ¹⁰ | 87 ¹⁰ | 98.2 ¹⁰ | – | – | – |
| GPQA Diamond | Hard, PhD-level multiple-choice questions in biology, chemistry and physics, written to resist simple web lookup | 40 | **72.5** | 13.8 | 62.1 ¹⁴ | 90.1 | 75.8 ¹³ | 84.9 ¹³ | 60.8 ¹³ | 75.8 ¹³ | 71.2 ¹³ | 86.0 ¹³ | 90.6 | 96.8 ¹³ |
| SimpleQA Verified | Short fact questions; tests what the model knows, and whether it declines instead of making things up | 144 | **19.4** | 6.5 | 6.0 ¹⁴ | 33.5 ⁵ | 10.4 | – | 6.7 ⁹ | 16.8 ⁹ | 13.2 | 45.7 | 72.2 | 78.5 |
| WritingBench ⁸ | Real-world writing tasks (here reports, summaries and technical documents) scored by a judge model against task-specific criteria | 8 | **64.2** | 14.0 | 47.5 ¹⁴ | – | 64.2 ¹¹ | – | 54.3 ¹¹ | 67.5 ¹¹ | 77.1 ⁷ | 79.8 ⁷ | – | – |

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

This folder holds scripts, configuration, benchmark plans and documentation only.
It contains no model weights, runtime binaries, third-party checkouts, datasets,
virtual environments, credentials, raw evaluation logs or git history from the
original installation. The original installation is not needed to use it.
`.gitignore` excludes generated and private content when setup is run again:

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

`glm53.service`, `glm53-download.service` and `glm53-gateway.service` are systemd templates.
`./install-services.sh --print` previews their rendered form without changing the
system. Setup renders them for the install directory, reloads systemd and enables
`glm53` and `glm53-gateway`; it does not start them before the reboot. To move an installation, rerun
`./setup.sh --dir <new directory>`. Base system configuration is limited to
`/etc/default/grub.d/99-glm53-gtt.cfg` followed by `update-grub`, plus the `glm53`
ufw rules if ufw is active. Review the scripts before granting sudo access.

When copying into a newly cloned repository, copy **this folder's contents**,
including `.gitignore`, rather than the old running installation. No repository
is initialized or pushed by these scripts. Inspect `git status --short` and the
staged diff before publishing. Third-party downloads remain subject to their own
licenses and access terms; they are fetched from upstream, not redistributed.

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

Downloaded files, the chat archive in the log directory and your API key remain until you remove them.
Installed software packages are not uninstalled by these steps.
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
