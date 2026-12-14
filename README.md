# GLM-5.3-Flash on Strix Halo

A reproducible setup serving **GLM-5.3-Flash** (2-bit `UD-IQ2_XXS`, 256K context,
MTP speculative decoding) on an **AMD Strix Halo with 128 GB unified memory**.
It serves an OpenAI-compatible API, and optionally
[VantaMCPd](https://github.com/ferzkopp/VantaMCPd) cluster tools over MCP, to the
devices on your **Tailscale** tailnet.

- **One script installs everything** (`setup.sh`): the pinned llama.cpp ROCm runtime,
  the checksummed model, GTT kernel settings, the gateway, a model key and systemd
  services that start at boot.
- **Tailscale is the security boundary** (required): the gateway listens only on the
  host's Tailscale address and on loopback. Every tailnet device can use the model
  and MCP without a key; the LAN cannot connect (SSH is unchanged). See
  [Security model](#security-model).
- **Gateway**: Traefik, a key injector that adds the backend keys, a
  [vLLM Semantic Router](https://vllm-sr.ai/) CPU classifier that selects reasoning
  effort, and a size-bounded OpenTelemetry archive of chat requests and responses.
- **VantaMCPd** (optional, `--with-vanta`): integrated through its HTTP mode at `/mcp`,
  with its dashboard at `/vanta/` (see [VantaMCPd](#vantamcpd-cluster-tools-over-mcp-optional)).
- **Monitoring**: Grafana at `/grafana/` (read-only without login) with Prometheus
  metrics for the model, GPU, unified memory and host, and Loki logs from journald,
  Traefik and Vanta's audit log (see [Monitoring](#monitoring-grafana-prometheus-and-loki)).
- **Clients**: any OpenAI-compatible client, including GitHub Copilot in VS Code
  (see [GitHub Copilot in VS Code](#github-copilot-in-vs-code)).
- **Measured**: decode about 20–28 tokens/s, and a quality benchmark suite with results
  compared against published scores (see [Quality benchmark](#quality-benchmark)).

```mermaid
%%{init: {"flowchart": {"curve": "linear", "nodeSpacing": 30, "rankSpacing": 35}}}%%
flowchart TB
    clients["Tailnet clients (100.64.0.0/10)<br/>VS Code Copilot, MCP clients<br/>OpenAI-compatible apps, browsers"]
    lan["LAN clients"]
    traefik["Traefik :8000<br/>Tailscale IP + 127.0.0.1 only<br/>Tailnet/localhost allowlist"]
    injector["Key injector :8093<br/>Model key, Vanta token"]
    normalizer["Request normalizer :8091<br/>Copilot compatibility"]
    router["vLLM Semantic Router :8899<br/>Vela 2.0 0.3B (CPU)<br/>Checks the model key"]
    llama["llama-server :8001<br/>GLM-5.3-Flash UD-IQ2_XXS<br/>ROCm iGPU - 256K - MTP<br/>Checks the model key"]
    vanta["VantaMCPd (optional)<br/>:8092 MCP, :7420 dashboard<br/>Checks the Vanta token"]
    nodes["Managed LAN nodes"]
    archiver["Chat archiver :8090"]
    otel["OpenTelemetry<br/>Collector"]
    logs[("/data/logs/otel<br/>Rotating JSONL files")]
    grafana["Grafana :3000<br/>Anonymous read-only"]
    prom[("Prometheus :9090<br/>Metrics, 30 days")]
    loki[("Loki :3100<br/>Logs, 30 days")]
    alloy["Grafana Alloy<br/>journald, Vanta audit log"]
    exporters["node_exporter :9100<br/>amdgpu exporter :9101"]

    clients -->|"Tailscale, no client keys<br/>/v1, /direct/v1, /mcp, /vanta/, /grafana/"| traefik
    traefik -->|"/v1 + model key"| normalizer
    normalizer -->|"Adapt extensions and preserve context"| router
    router -->|"reasoning_effort: low / high / max"| llama
    traefik -->|"/direct/v1 + model key, /health"| llama
    traefik -->|"/mcp + Vanta token, /vanta/"| vanta
    traefik -->|"/grafana/"| grafana
    traefik -. "forwardAuth: key for the route" .-> injector
    vanta -->|"SSH"| nodes
    lan -. "Refused: no LAN listener" .-x traefik
    traefik -. "Request + response tap" .-> archiver
    archiver -. "GenAI events" .-> otel
    traefik -. "OTLP telemetry" .-> otel
    router -. "Traces" .-> otel
    otel -. "Write to disk" .-> logs
    otel -. "Traefik metrics" .-> prom
    otel -. "Access logs" .-> loki
    prom -. "Scrape (model key)" .-> llama
    prom -. "Scrape" .-> exporters
    vanta -. "Audit log file" .-> alloy
    alloy -. "Push" .-> loki
    grafana -. "Query" .-> prom
    grafana -. "Query" .-> loki

    classDef client fill:#f1f5f9,stroke:#64748b,color:#0f172a
    classDef blocked fill:#fee2e2,stroke:#dc2626,color:#7f1d1d
    classDef api fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
    classDef key fill:#ffedd5,stroke:#ea580c,color:#7c2d12
    classDef inference fill:#ede9fe,stroke:#7c3aed,color:#4c1d95
    classDef mcp fill:#fef9c3,stroke:#ca8a04,color:#713f12
    classDef telemetry fill:#dcfce7,stroke:#16a34a,color:#14532d
    classDef monitoring fill:#ccfbf1,stroke:#0d9488,color:#134e4a
    class clients client
    class lan blocked
    class traefik,normalizer,router api
    class injector key
    class llama inference
    class vanta,nodes mcp
    class archiver,otel,logs telemetry
    class grafana,prom,loki,alloy,exporters monitoring
    linkStyle 0,1,2,3,4,5,6 stroke:#2563eb,stroke-width:2px
    linkStyle 7 stroke:#ea580c,stroke-width:1.5px
    linkStyle 8 stroke:#ca8a04,stroke-width:1.5px
    linkStyle 9 stroke:#dc2626,stroke-width:1.5px
    linkStyle 10,11,12,13,14 stroke:#16a34a,stroke-width:1.5px
    linkStyle 15,16,17,18,19,20,21,22 stroke:#0d9488,stroke-width:1.5px
```

**Solid blue arrows** show API, MCP and dashboard traffic, the **orange arrow** the key
lookup, **dashed green arrows** chat capture and telemetry files, and **dashed teal
arrows** monitoring. Traefik listens only on the Tailscale address and `127.0.0.1`;
every other listener binds loopback, so LAN connections are refused (**red**). Clients
send no keys: for each API request, Traefik asks the key injector for the route's key
and adds it, and the router, llama-server and VantaMCPd still check it, so the backends
answer only the gateway. Of the monitoring stack, only Grafana is published. All server
components run on the Strix Halo: Traefik, the key injector, normalizer, router,
archiver, collector and monitoring stack in Docker (`glm53-gateway`), llama-server as
`glm53.service`, and VantaMCPd as its own service, which reaches the nodes it manages
over SSH.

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

- `--with-vanta [--vanta-token FILE] [--vanta-logs DIR]` (off by default): route `/mcp`
  and `/vanta/` to a [VantaMCPd](https://github.com/ferzkopp/VantaMCPd) HTTP daemon
  already running on this host, and ship its audit log to Grafana; see
  [VantaMCPd](#vantamcpd-cluster-tools-over-mcp-optional).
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
   `install-services.sh`, the unit templates, `server.env` and the `gateway/` files) into
   the install directory. It records that directory in the clone's `install-dir` file,
   which the benchmark scripts read.
3. Downloads the pinned runtime, verifies its SHA256 and extracts it to `runtime/`.
4. Generates a fresh model key (`api-key`, mode 0600), which only the gateway uses, and
   a Grafana admin password (`grafana-admin-password`, mode 0600).
5. Sets the listen addresses: llama-server on `127.0.0.1:8001`, Traefik on port 8000 of
   the Tailscale address and `127.0.0.1`. If ufw is active, it allows port 8000 on
   `tailscale0` and removes LAN rules from earlier versions (see
   [Security model](#security-model)).
6. Writes `gateway/gateway.env` and pulls the pinned gateway and monitoring images (see
   [Gateway](#gateway-semantic-routing-and-chat-archive) and
   [Monitoring](#monitoring-grafana-prometheus-and-loki)).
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

### Verify after reboot

```bash
python3 /data/glm53/check-endpoint.py   # use your install directory
```

`check-endpoint.py` verifies the services and waits up to 300 seconds (adjust with
`--wait`) for model loading, including the router's first-start download. It sends a
short chat request without a client key and checks the answer, loss-preserving
follow-up compatibility (reasoning metadata and an unknown client field, including the
adaptation response header), the routing decision and the archived exchange. It also
checks the [security model](#security-model):

- A wrong client key is replaced by the gateway, and llama-server itself still rejects
  requests without the model key.
- The model, gateway and Vanta ports listen only on loopback, except Traefik on the
  Tailscale address, which must still be this host's.
- Each Tailscale URL serves `/v1/models` and Grafana without a key, and every LAN
  address refuses connections to port 8000.

It checks the [monitoring stack](#monitoring-grafana-prometheus-and-loki) too: Grafana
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
| traefik | `traefik:v3.8.2` | Entry point on port 8000 of the Tailscale address and loopback; admits only tailnet and localhost clients; the `tap` middleware copies chat requests and responses to the archive | ~25 MiB |
| key-injector | `python:3.14-alpine` | Loopback port 8093; `gateway/key-injector.py` supplies the model key and the Vanta token to Traefik's `forwardAuth` | 64 MiB limit |
| request-normalizer | `python:3.14-alpine` | Loopback port 8091; loss-preserving chat compatibility adapter with bounded schema-error retries and unbuffered successful responses | 256 MiB limit |
| semantic-router | `vllm-sr:v0.5.0` | Checks the model key and picks GLM's `reasoning_effort` per request | ~2.2–3.5 GiB |
| chat-archiver | `python:3.14-alpine` | `gateway/chat-archiver.py`: pairs request and response, rebuilds streamed answers, drops credentials | ~20 MiB |
| otel-collector | `opentelemetry-collector-contrib:0.167.0` | Writes size-bounded OTLP JSON files | ~50 MiB |

The whole gateway uses about 2.5–4 GiB of the roughly 13 GiB left after GLM loads; the
[monitoring stack](#monitoring-grafana-prometheus-and-loki) adds about 0.7 GiB.

**Semantic routing.** Vela 2.0 0.3B runs on the CPU and classifies requests in about
40 ms. Its 1.2 GB download is cached in `gateway/state/router-models` on first
start. It rates the request easy, medium or hard, and the recipe in
`gateway/router/config.yaml` maps that to GLM's three effort levels:

| Decision | When | GLM `reasoning_effort` |
|---|---|---|
| `hard-max-effort` | complexity signal says `hard` | `max` |
| `medium-high-effort` | complexity signal says `medium` (most coding-agent tasks) | `high` |
| `default-low-effort` | `easy`, or no verdict | `low` |

- Clients keep using model `glm-5.3-flash`; the listener routes every model name through
  the recipe (`vllm-sr/auto`). The decision overrides any effort the client sends.
- The complexity signal scores only the last user message. Coding agents add their own
  context as user messages: GitHub Copilot appends a `<system_reminder>` tool list, which
  Vela rated hard every time and which sent almost every turn to the top effort.
  `global.router.routing_input` therefore skips reminder-only user messages and strips
  Copilot context blocks (`<system_reminder>`, `<current_datetime>`, `<tagged_files>`, …)
  from the routing text. GLM still receives the full request. Agent tool-call follow-ups
  keep the decision of their user turn.
- `max` effort can reason for many minutes (64K output tokens take about 55 minutes).
- Preview a decision without generating an answer:
  `curl -s -X POST http://127.0.0.1:8898/api/v1/routing/preview -H 'Content-Type: application/json' -d '{"model":"vllm-sr/auto","messages":[{"role":"user","content":"Reply with OK."}]}'`
  (`routing_decision` and `signal_confidences` in the answer).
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
  `/direct/v1` and `/health` bypass the normalizer. Traefik's tap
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
| `access.jsonl` | Traefik access logs (no headers); also sent to Loki | 4 × 128 MiB |
| `metrics.jsonl` | Traefik metrics; also sent to Prometheus | 2 × 128 MiB |

- Each chat record has the trace ID of its Traefik and router spans, so it can be
  joined with `traces.jsonl`.
- Messages follow the GenAI semantic conventions (`role`, `parts` with `text`,
  `reasoning`, `tool_call` and `tool_call_response`). Requests to other APIs
  (`/v1/responses`, `/v1/messages`) keep the request body as sent.
- `Authorization` and other credential headers are never stored.
- Bodies above 16 MiB (request) or 32 MiB (response) are cut, and the record is marked
  `vsr.*.body_truncated`.
- The archive holds full prompts and answers: treat `/data/logs` as confidential.

Example Grafana monitoring dashboard showing model throughput, gateway traffic,
memory usage and GPU telemetry:

![GLM-5.3-Flash monitoring dashboard on Strix Halo](docs/MonitoringDashboard.png)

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

The router's management API listens on `127.0.0.1:8898`. Its Prometheus metrics
server can only bind all interfaces, so the gateway turns it off (`-metrics-port=0`);
router traces still reach the collector, and the Grafana dashboard charts routing from
the router's JSON log (`routing_decision` and `router_replay_complete` events) in Loki.

## VantaMCPd: cluster tools over MCP (optional)

[VantaMCPd](https://github.com/ferzkopp/VantaMCPd) lets an agent manage LAN nodes over
SSH. With `--with-vanta`, the gateway integrates its HTTP mode next to the model, so a
tailnet client such as VS Code uses both from one host. Setup does not install VantaMCPd.

**Prerequisite:** run VantaMCPd's own Linux HTTP service on this host. The daemon must
listen on `127.0.0.1:8092` (MCP) and `127.0.0.1:7420` (dashboard), and its token must be
in `~/.config/vanta/http-token` (mode 0600). Enroll the nodes with Vanta's tools.

```bash
./setup.sh --dir /data/glm53 --with-vanta   # --vanta-token FILE for another path
sudo -A systemctl restart glm53-gateway
python3 /data/glm53/check-endpoint.py       # checks /mcp and /vanta/ and prints the URLs
```

| Path | Upstream | Access |
|---|---|---|
| `/mcp` | `127.0.0.1:8092/mcp` (Streamable HTTP) | Tailnet and localhost clients, no client token; the gateway adds `Authorization: Bearer <token>`, which Vanta checks |
| `/vanta/` | `127.0.0.1:7420/`, prefix removed | Tailnet and localhost clients, no login |

- The token stays on the host: the key injector mounts the token file read-only and
  adds it to `/mcp` requests, replacing any `Authorization` header a client sends.
  VantaMCPd still checks it, so only the gateway can use `127.0.0.1:8092`.
- Like the model, both paths accept only Tailscale (`100.64.0.0/10`) and localhost
  clients, and Traefik listens only on the Tailscale address and loopback.
- `/vanta` redirects to `/vanta/`. Traefik sends `Host: 127.0.0.1`, which Vanta requires.
- Vanta requests are not chat-archived. Vanta keeps its own audit log, which Grafana
  shows on the **VantaMCPd** dashboard (see [Monitoring](#monitoring-grafana-prometheus-and-loki)),
  and Traefik's access log covers both paths. Setup finds the audit log directory in
  Vanta's configuration (`monitoring.logDir`, default `~/.vanta/logs`); pass
  `--vanta-logs DIR` if it is elsewhere.
- Every tailnet device gets root-level access to every enrolled node through Vanta's
  tools. Restrict who can reach port 8000 with Tailscale ACLs if the tailnet is shared.
  Never commit the token.
- Add the printed values to Vanta's inventory and restart `vantamcpd`:
  `"monitoring": {"trustedOrigins": ["http://<host>.<tailnet>.ts.net:8000"],
  "publicUrl": "http://<host>.<tailnet>.ts.net:8000/vanta/"}`. Then Vanta's
  `cluster_monitor` tool links to the gateway dashboard.

VS Code (`.vscode/mcp.json` or the user MCP configuration), for every session type,
including Copilot CLI and background sessions:

```json
{
  "servers": {
    "vanta-http": {
      "type": "http",
      "url": "http://<host>.<tailnet>.ts.net:8000/mcp"
    }
  }
}
```

- Replace the host with the MagicDNS name or Tailscale address printed by
  `check-endpoint.py`. No header or key is needed; remove an old `Authorization`
  header (the gateway would replace it anyway).
- Keep tool approval on for Vanta tools. Their results (command output, file contents
  and host names) enter the model context and the chat archive.
- Rerunning setup without `--with-vanta` removes the routes. Stop VantaMCPd separately.

Rotate the token (for example after it was exposed) on the Strix Halo:

```bash
(umask 077; openssl rand -hex 32 > ~/.config/vanta/http-token.new) && mv ~/.config/vanta/http-token.new ~/.config/vanta/http-token
sudo -A systemctl restart vantamcpd glm53-gateway
```

- The new file is created with mode 0600 and replaces the old one atomically.
- `vantamcpd` and the key injector read the token only at startup; restarting the
  gateway also recreates the injector's mount of the replaced file.
- Clients need no change, because they never hold the token.

## Monitoring: Grafana, Prometheus and Loki

The gateway includes a monitoring stack. Only Grafana is published, at
`http://<host>.<tailnet>.ts.net:8000/grafana/`, under the same rules as the API: tailnet
and localhost clients only. Everything else listens on loopback.

| Container | Image | Role | Memory (measured / limit) |
|---|---|---|---|
| grafana | `grafana-oss:13.0.2` | Dashboards on `127.0.0.1:3000`, served by Traefik at `/grafana/` | ~370 MiB / 768 MiB |
| prometheus | `prometheus:v3.17.0` | Metrics on `127.0.0.1:9090`; scrapes llama-server (with the model key), node_exporter and the amdgpu exporter, and receives Traefik's metrics from the collector over OTLP | ~70 MiB / 512 MiB |
| loki | `loki:3.7.11` | Logs on `127.0.0.1:3100`, single binary on the filesystem | ~100–150 MiB / 768 MiB |
| alloy | `alloy:v1.22.1` | Ships journald and Vanta's audit log to Loki; `127.0.0.1:12345` | ~60 MiB / 256 MiB |
| node-exporter | `node-exporter:v1.13.1` | Host CPU, memory, pressure, disk and network on `127.0.0.1:9100` | ~10 MiB / 64 MiB |
| gpu-exporter | `python:3.14-alpine` | `gateway/gpu-exporter.py` on `127.0.0.1:9101`: GPU busy, GTT and VRAM use, temperature, power and clock from amdgpu sysfs | ~13 MiB / 64 MiB |

- **Memory.** Together about 0.7 GiB; the limits cap it at 2.4 GiB. These containers
  have a high OOM score (`oom_score_adj: 800`), so under memory pressure the kernel stops
  them before llama-server or the router.
- **Retention.** Prometheus keeps 30 days (at most 8 GB) in `gateway/state/prometheus`;
  Loki keeps 30 days in `gateway/state/loki`.
- **Access.** Anonymous visitors are Viewers: they see dashboards but cannot edit them
  or use Explore. Sign in as `admin` with the password in `grafana-admin-password` in the
  install directory to edit or explore. Provisioned dashboards are read-only; save a copy
  to change one. Sign-up and new organizations are off.
- **Privacy.** Loki holds service logs, Traefik access logs (client address, path,
  status, no headers) and Vanta's commands (secrets redacted by Vanta). Chat prompts and
  answers stay in the file archive only and never reach Loki or Grafana. Every tailnet
  device can read these logs.

Dashboards (folder **Strix Halo**):

| Dashboard | Content |
|---|---|
| GLM-5.3 on Strix Halo | Decode and prompt speed, MTP draft acceptance, token rates, llama-server queue, gateway requests and p95 latency by route; semantic router (from its JSON log in Loki): requests per decision, effort mix (low, high, max), routing overhead, schema rejections and failures, Vela's easy/medium/hard confidences per request, duration and tokens per decision, and a routing log; GTT use, available RAM, swap, memory pressure, GPU busy, power and temperature, CPU and disk; logs: journald warnings and errors, llama-server, each gateway container, Traefik 4xx/5xx, kernel (amdgpu, OOM), SSH and Tailscale |
| VantaMCPd | Node filter; nodes seen, commands, agent commands, failures, timeouts and truncated output, sudo use; commands, failures and p95 duration per node; agent commands per MCP tool and per module, background (engine) work by task, a per-tool summary (nodes, failures, sudo, duration, output size) and a per-node summary (address, commands, failures, duration, output); logs of agent actions with tool parameters, failed commands, the `vantamcpd` service and all commands |

Logs in Loki, by label:

| Source | Selector | Labels |
|---|---|---|
| journald | `{job="journal"}` | `unit` (`glm53.service`, `glm53-gateway.service`, `glm53-download.service`, `vantamcpd.service`, `tailscaled.service`, `docker.service`, `ssh.service`, `kernel`), `service_name`, `level`, and `container` for gateway lines |
| Vanta audit log | `{service_name="vanta"}` | `node`, `origin` (`agent` for MCP tools, `engine` for dashboard polling), `kind`, `ok`; `tool`, `sudo` and `module` as structured metadata |
| Traefik access log | `{service_name="traefik"}` | Access-log fields (`RouterName`, `DownstreamStatus`, `ClientHost`, `Duration`, …) as structured metadata |

Alloy reads the journal through the `adm` group, which Ubuntu's journal ACL allows,
and Vanta's log directory read-only. It reads at most the last 24 hours of the journal
on first start. Loki rejects records that arrive more than an hour older than newer
records of the same stream, so part of an older Vanta file can be skipped on the first
import. Backfilled history also appears in queries only after Loki stores it, up to
30 minutes later (`curl -X POST http://127.0.0.1:3100/flush` stores it at once).

Example queries for **Explore** (as admin):

```text
{service_name="vanta", origin="agent"} | json | line_format "{{.node}} {{.tool}}: {{.command}}"
sum by (node) (count_over_time({service_name="vanta", ok="false"}[1h]))
{unit="glm53-gateway.service", container="semantic-router"} |= "routing_decision"
sum by (decision) (count_over_time({container="semantic-router"} |= "\"msg\":\"routing_decision\"" | json decision [1h]))
{unit="kernel"} |~ "(?i)amdgpu|out of memory"
```

Reset the admin password (Grafana reads the password file only when it first creates its
database):

```bash
cd /data/glm53/gateway   # your install directory
docker compose --env-file gateway.env exec grafana grafana cli admin reset-admin-password "$(cat ../grafana-admin-password)"
```

To use a new password, write it to `grafana-admin-password` (mode 0600) first.

## API

| | |
|---|---|
| Endpoint | `http://<host>:8000/v1`, where `<host>` is the Tailscale MagicDNS name or `100.x` address, or `127.0.0.1` on the server (`check-endpoint.py` lists them). `/v1` is routed and `/direct/v1` is not. |
| Model ID | `glm-5.3-flash` (the routed `/v1/models` lists `vllm-sr/auto`; both names work) |
| Authentication | None from clients: being on the tailnet (or on the server) is the access check. Clients that insist on a key can send any value; the gateway replaces it. |
| Model key | `api-key` in the install directory (mode 0600), used only by the gateway, the router and llama-server; never commit or share it |

- `reasoning_effort` accepts `low`, `high` or `max`, top level or in
  `chat_template_kwargs`. Other values (including `medium`) become `max`; omitted
  values default to `low` (`glm53.service`). The router overrides this on `/v1`.
- For plain chat clients, pass `clear_thinking=true` so earlier reasoning isn't kept in the context.

### Security model

The **tailnet is the security boundary**: a device that can reach this host over
Tailscale can use the model and, with `--with-vanta`, VantaMCPd. The LAN cannot.

- **Listeners.** Traefik listens on port 8000 of this host's Tailscale address
  (`GLM_TAILSCALE_IP` in `gateway/gateway.env`) and of `127.0.0.1`. Every other
  model, gateway and Vanta port binds loopback. LAN connections to port 8000 are
  refused, because nothing listens there. SSH (port 22) is not changed.
- **Allowlist.** Every route, including `/health`, admits only `100.64.0.0/10` and
  `127.0.0.1`; other sources get 403. This also covers containers on Docker bridge
  networks.
- **Keys stay on the server.** For `/v1` and `/direct/v1`, Traefik's `forwardAuth` asks
  the key injector for the model key; for `/mcp`, for the Vanta token. Traefik then
  sets that `Authorization` header and replaces any value from the client. The
  router, llama-server and VantaMCPd still check their keys, so their loopback ports
  answer only requests carrying the key files' contents. The key injector rechecks the
  client address that Traefik reports and never logs keys. The archive tap runs before
  the injection, so archived requests never contain a key.
- **Encryption.** Tailscale encrypts traffic between devices (WireGuard); the HTTP
  inside the tunnel is plain.
- **Who has access.** Every device and user on the tailnet that Tailscale ACLs allow to
  reach this host on port 8000, and every user with a shell on the server (through
  `127.0.0.1:8000`). On a shared tailnet, restrict port 8000 with
  [Tailscale ACLs](https://tailscale.com/kb/1018/acls), especially with Vanta, whose
  tools have root access to the enrolled nodes.
- **Monitoring.** Grafana at `/grafana/` is read-only for these clients; editing needs
  its admin login. Its dashboards show service, SSH and kernel logs and Vanta's commands,
  but no chat content. Prometheus, Loki, Alloy and the exporters listen on loopback only.
- **Firewall.** If ufw is active, setup allows TCP 8000 on `tailscale0` (tagged
  `glm53`) and removes the LAN-range rules of earlier versions. Inactive ufw is left
  unchanged; the listen addresses alone keep the LAN out.
- **Boot.** `glm53-gateway` starts after `tailscaled` and waits up to 2 minutes for the
  Tailscale address. If the address is still missing, Docker restarts Traefik until it
  can bind. If the host's Tailscale address changes (for example after re-adding the
  node), rerun `./setup.sh --dir <install directory>` and restart `glm53-gateway`.
- **IPv6.** Only the Tailscale IPv4 address is served. Clients resolving the MagicDNS
  name to its IPv6 address fall back to IPv4 after a refused connection.
- **Without Tailscale.** From a machine without Tailscale, tunnel over SSH:
  `ssh -N -L 8000:127.0.0.1:8000 <ssh-host>`, then use `http://127.0.0.1:8000/v1`.

Local test without a key (on the server):

```bash
python3 - <<'PY'
import json, urllib.request
data = json.dumps({
    "model": "glm-5.3-flash",
    "messages": [{"role": "user", "content": "What is 17 times 23?"}],
    "max_tokens": 128,
    "reasoning_effort": "low"
}).encode()
request = urllib.request.Request(
    "http://127.0.0.1:8000/direct/v1/chat/completions", data=data,
    headers={"Content-Type": "application/json"})
with urllib.request.urlopen(request, timeout=300) as response:
    print(response.read().decode())
PY
```

### GitHub Copilot in VS Code

Add the server as a custom OpenAI-compatible endpoint in VS Code's Copilot model
picker (tested with Copilot Chat in agent mode).

Example GLM-5.3-Flash run generating a notes app in VS Code Copilot agent mode:

![Sample GLM-5.3-Flash coding run in VS Code Copilot](docs/SampleRun.png)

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
install -m 0644 gateway/{compose.yaml,traefik-dynamic.yaml,otelcol.yaml,prometheus.yaml,loki.yaml} \
  gateway/{alloy.alloy,chat-archiver.py,request-normalizer.py,key-injector.py,gpu-exporter.py} \
  /data/glm53/gateway/
rm -rf /data/glm53/gateway/grafana && cp -r gateway/grafana /data/glm53/gateway/
install -m 0644 check-endpoint.py /data/glm53/check-endpoint.py
cd /data/glm53/gateway
docker compose --env-file gateway.env config --quiet
docker compose --env-file gateway.env up -d --remove-orphans
python3 /data/glm53/check-endpoint.py
```

Skip the copy commands if the clone is already the install directory. `up -d`
recreates only containers whose configuration changed; edits to bind-mounted files
need `--force-recreate <service>` (Grafana reloads dashboard files by itself). Do not
restart `glm53`. Setup reruns also install these files. Installations from before the
[security model](#security-model) or the [monitoring stack](#monitoring-grafana-prometheus-and-loki)
need one setup rerun instead, which updates `gateway.env`, the gateway unit, the Grafana
password and the state directories. For regression tests without Docker or inference, run
`python3 -m unittest discover -s gateway -p 'test_*.py'`.

1. Run `python3 /data/glm53/check-endpoint.py` and pick a Tailscale URL from its list.
2. In VS Code, press `Ctrl+Shift+P` and run **Chat: Manage Language Models**.
3. Choose **Add Models** → **Custom Endpoint**, then **Chat Completions**.
4. Enter:
   - **URL:** the endpoint URL with `/chat/completions` appended, for example
     `http://<host>.<tailnet>.ts.net:8000/v1/chat/completions`
   - **API key:** not needed. If VS Code asks for one, enter any placeholder such as
     `tailnet`; the gateway replaces it with the model key.
   - **Model ID:** `glm-5.3-flash` (also accepted by the routed endpoint)
   - **Tool calling:** on, because agent mode needs it. llama-server supports tools with `--jinja`.
   - **Vision:** off; no image projector is loaded.
   - **Context limits:** input plus output must fit the server's `GLM_CTX`
     (262144 by default); see below.
5. Select **GLM-5.3 Flash** in the chat model picker. To check that requests arrive, run
   `journalctl -u glm53 -f`, or look at the newest records in `/data/logs/otel/chat.jsonl`.

Example entry: replace the placeholders. VS Code may keep a generated `apiKey`
reference to a placeholder value; the real model key never leaves the server:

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
      "url": "http://<host>.<tailnet>.ts.net:8000/v1/chat/completions",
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
- The gateway chooses `low`, `high` or `max` effort per request. To bypass it, use
  `/direct/v1/chat/completions`: client effort is preserved, defaulting to `low`
  when omitted. Both API paths through port 8000 archive Copilot exchanges.

## Tuning

Edit `server.env` in the install directory, then run `sudo -A systemctl restart glm53`.
Rerunning setup keeps your edits, except that it sets `GLM_HOST` and `GLM_PORT`.

- `GLM_HOST` and `GLM_PORT` are llama-server's listen address, `127.0.0.1:8001` behind
  the gateway.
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
| `api-key` | `./setup.sh` generates a fresh model key with mode 0600 in the install directory; only the gateway and backends use it. |
| `grafana-admin-password` | `./setup.sh` generates it with mode 0600 in the install directory. |
| `install-dir` | `./setup.sh` records the install directory in the clone for the benchmark scripts. |
| `gateway/gateway.env`, `gateway/router/`, `gateway/state/` (router model cache, about 1.2 GB; Prometheus, Loki, Grafana and Alloy data) | `./setup.sh` writes the env file and router configuration; the router downloads its model on first start, and the monitoring stack rebuilds its data. |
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
  otel/opentelemetry-collector-contrib:0.167.0 python:3.14-alpine \
  grafana/grafana-oss:13.0.2 prom/prometheus:v3.17.0 grafana/loki:3.7.11 \
  grafana/alloy:v1.22.1 prom/node-exporter:v1.13.1

# GTT settings
sudo -A rm /etc/default/grub.d/99-glm53-gtt.cfg
sudo -A update-grub
# then reboot manually

# Firewall rules (only if ufw was active during setup)
sudo -A ufw status numbered   # delete the rules commented "glm53" with: sudo -A ufw delete <n>
```

Downloads, the chat archive, monitoring data (`gateway/state/`), the model key and
installed packages remain. Tailscale and
VantaMCPd are not touched.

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
