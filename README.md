# GLM-5.3-Flash on Strix Halo

Run **GLM-5.3-Flash**, a frontier-class open-weight reasoning model, on a single
**AMD Strix Halo** mini PC with **128 GB unified memory**, and use it from GitHub Copilot
in VS Code or any OpenAI-compatible client anywhere on your **Tailscale** tailnet.

One script installs the pinned, checksummed model and runtime, a gateway that picks the
reasoning effort for every request, a chat archive and Grafana monitoring.

![GLM-5.3-Flash building a notes app in VS Code Copilot agent mode](docs/SampleRun.png)

## Why this setup

- **A frontier-class model on your desk.** GLM-5.3-Flash in Unsloth's 2-bit `UD-IQ2_XXS`
  quant (about 95 GB) runs entirely on the Strix Halo iGPU with a **256K context**. On
  the same benchmark harness it matches or beats Claude Haiku 4.5 on every test both ran
  (see [Benchmarks](#benchmark-highlights)).
- **Fast enough for agents.** MTP speculative decoding gives **20–28 tokens/s** decode,
  and prefix caching keeps follow-up turns of long agent sessions quick.
- **One command to install.** `setup.sh` downloads and verifies the pinned llama.cpp ROCm
  runtime and the model, sets the GTT kernel limits, and installs the gateway, a model
  key and systemd services that start at boot.
- **Private by default.** The gateway listens only on the host's Tailscale address and
  on loopback; the LAN cannot connect. Clients need no API key: the gateway adds the
  model key on the server.
- **The right effort for each request.** A [vLLM Semantic Router](https://vllm-sr.ai/)
  classifier on the CPU rates every request easy, medium or hard and runs GLM at
  reasoning effort `low`, `high` or `max`.
- **Built for coding agents.** Tool calling works with Copilot agent mode, and a
  compatibility layer adapts Copilot's request extensions without losing context.
- **Everything observable.** Grafana dashboards cover the model, GPU, unified memory,
  routing decisions and logs, and an OpenTelemetry archive keeps every chat exchange.
- **Images too (optional).** A vision model (Qwen3.5-9B) on a spare NVIDIA GPU elsewhere
  on the LAN, served by VantaMCPd, describes attached screenshots and images, so GLM
  answers chats with images without losing its tools or context.
- **Cluster tools over MCP (optional).** [VantaMCPd](https://github.com/ferzkopp/VantaMCPd)
  lets the agent manage LAN nodes over SSH and run modules on spare hardware (sandboxed
  Python, OCR, browser retrieval, text tools and more), served next to the model by the
  same gateway.

![Grafana dashboard with model throughput, gateway traffic, memory and GPU telemetry](docs/MonitoringDashboard.png)

## Architecture

```mermaid
%%{init: {"flowchart": {"curve": "linear", "nodeSpacing": 30, "rankSpacing": 35}}}%%
flowchart TB
    clients["Tailnet clients (100.64.0.0/10)<br/>VS Code Copilot, MCP clients<br/>OpenAI-compatible apps, browsers"]
    lan["LAN clients"]
    traefik["Traefik :8000<br/>Tailscale IP + 127.0.0.1 only<br/>Tailnet/localhost allowlist"]
    injector["Key injector :8093<br/>Model key, Vanta token"]
    normalizer["Request normalizer :8091<br/>Copilot compatibility<br/>Image descriptions"]
    router["vLLM Semantic Router :8899<br/>Vela 2.0 0.3B (CPU)<br/>Checks the model key"]
    llama["llama-server :8001<br/>GLM-5.3-Flash UD-IQ2_XXS<br/>ROCm iGPU - 256K - MTP<br/>Checks the model key"]
    vision["Vision model (optional)<br/>Qwen3.5-9B on a LAN CUDA GPU<br/>VantaMCPd vision-inference, :8100"]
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
    normalizer -->|"Images to describe + vision key"| vision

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
    class llama,vision inference
    class vanta,nodes mcp
    class archiver,otel,logs telemetry
    class grafana,prom,loki,alloy,exporters monitoring
    linkStyle 0,1,2,3,4,5,6,23 stroke:#2563eb,stroke-width:2px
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
over SSH. The optional vision model runs on one of those nodes, an NVIDIA GPU on the LAN
that accepts only the Strix Halo's address and the vision key; the normalizer has it
describe chat images, because GLM reads text only.


## Quickstart

**You need:** a 128 GB Strix Halo (gfx1151) with a small BIOS UMA reservation (tested:
2 GiB); Ubuntu 24.04 or newer with systemd and GRUB (tested: Ubuntu Server 26.10, Linux
7.3) with working `amdgpu`/KFD support and 4 KiB pages; 110 GiB of free disk; and
[Tailscale](https://tailscale.com/download/linux) connected on the host. Details:
[Installation](docs/installation.md#hardware-and-os-prerequisites).

1. **Check the host:**

   ```bash
   uname -r; getconf PAGESIZE   # expected page size: 4096
   ls -l /dev/kfd
   tailscale ip -4              # this host's 100.x address
   ```

2. **Install** as a normal user, not root. Setup asks for an install directory
   (`/data/glm53` if `/data` exists) and downloads about 102 GB; rerun it to resume.

   ```bash
   git clone https://github.com/ferzkopp/StrixHaloGLM53Setup.git
   cd StrixHaloGLM53Setup
   ./setup.sh --check   # optional, read-only prerequisite check
   sudo -v              # authorize sudo (skip if askpass is configured)
   ./setup.sh           # add --with-vanta to integrate VantaMCPd
   ```

3. **Reboot** when setup has finished (the GTT kernel settings need it), then **verify**:

   ```bash
   python3 /data/glm53/check-endpoint.py   # use your install directory
   ```

   It checks the model, gateway, security and monitoring, and prints the endpoint URLs:
   `http://<host>.<tailnet>.ts.net:8000/v1` (model `glm-5.3-flash`, no API key).

4. **Connect a client.** In VS Code run **Chat: Manage Language Models** → **Add Models**
   → **Custom Endpoint** → **Chat Completions**, enter
   `http://<host>.<tailnet>.ts.net:8000/v1/chat/completions` and model `glm-5.3-flash`,
   and turn tool calling on (full steps: [GitHub Copilot in VS Code](docs/vscode-copilot.md)).
   Any other OpenAI-compatible client works too:

   ```bash
   curl http://<host>.<tailnet>.ts.net:8000/v1/chat/completions \
     -H 'Content-Type: application/json' \
     -d '{"model": "glm-5.3-flash", "messages": [{"role": "user", "content": "Hello!"}]}'
   ```

5. **Watch it work** in Grafana at `http://<host>.<tailnet>.ts.net:8000/grafana/`
   (read-only without login).

## Performance at a glance

Measured on the reference system with 256K context and MTP draft length 3
([details](docs/performance.md)):

| Metric | Value |
|---|---|
| Decode, 512 tokens at effort low | 27.7 t/s code, 19.4 t/s prose, 23.6 t/s reasoning |
| Decode at 14K context depth | 19.9 t/s |
| Prefill | about 190 t/s at a 14K prompt; about 73 t/s at 50K depth |
| MTP draft acceptance | 78% |
| Model load | about 75 s |
| Memory | 101.6 GiB GTT after load; at least 13.8 GiB RAM left for the gateway and host |

## Benchmark highlights

[Inspect Evals](https://ukgovernmentbeis.github.io/inspect_evals/) results for this
setup, next to Claude Haiku 4.5 run through the same harness, items, effort and judge:

| Test | What it measures | This setup | Claude Haiku 4.5, same harness |
|---|---|---|---|
| tau2 retail | Customer service with tools and a simulated customer | **89.1** | – |
| BFCL multi-turn | Tool use across conversations with changing state | **71.7** | – |
| IFEval (prompt-strict) | Following programmatically checked instructions | **83.5** | 83.5 |
| HumanEval | Python functions that must pass hidden unit tests | **98.2** | 92.5 |
| GPQA Diamond | PhD-level science questions | **72.5** | 62.1 |
| SimpleQA Verified | Factual knowledge and abstention | **19.4** | 6.0 |
| WritingBench | Judge-scored reports and technical writing | **64.2** | 47.5 |

Sample sizes are small (8 to 200 items), so intervals are wide. BFCL and tau2 need tool
calls, which the Haiku adapter does not support. The [full results](docs/benchmarks.md)
include confidence intervals, settings and published scores of the full-precision
model, 16 GB-class models, gpt-oss-120b and frontier models.

## Documentation

| Guide | Content |
|---|---|
| [Installation](docs/installation.md) | Prerequisites, pinned artifacts, what `setup.sh` does and changes, options, verification |
| [Operations](docs/operations.md) | Service and gateway control, updating the gateway, tests, rollback |
| [Performance and tuning](docs/performance.md) | Server configuration, measured speed and memory, long-context test, `server.env` tuning |
| [Gateway](docs/gateway.md) | Containers, semantic routing and effort levels, chat archive and telemetry |
| [Security model](docs/security.md) | Tailnet boundary, listeners, keys, firewall, access without Tailscale |
| [API](docs/api.md) | Endpoints, model ID, `reasoning_effort`, a local test |
| [GitHub Copilot in VS Code](docs/vscode-copilot.md) | Custom endpoint setup, context limits, follow-up compatibility |
| [Pi agent](docs/pi.md) | Local model and Vanta MCP configuration, skills and module catalog, prompt-cache warm-up, refresh procedure |
| [Vision model](docs/vision.md) | Optional: a VantaMCPd vision-inference model on a CUDA GPU describes chat images for GLM |
| [VantaMCPd](docs/vanta.md) | Optional cluster tools over MCP: why, modules, agent routing rules, example prompts, setup, access, token rotation |
| [Monitoring](docs/monitoring.md) | Grafana, Prometheus and Loki: dashboards, retention, access, log queries |
| [Benchmarks](docs/benchmarks.md) | Running the suite, judge setup, full results and sources |
| [Repository contents](docs/repository.md) | What is in git, what setup recreates, publishing notes |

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
