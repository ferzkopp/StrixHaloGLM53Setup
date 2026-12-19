# Gateway: semantic routing and chat archive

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
[monitoring stack](monitoring.md) adds about 0.7 GiB.

## Semantic routing

Vela 2.0 0.3B runs on the CPU and classifies requests in about
40 ms. Its 1.2 GB download is cached in `gateway/state/router-models` on first
start. It rates the request easy, medium or hard, and the recipe in
`gateway/router/config.yaml` maps that to GLM's three effort levels:

| Decision | When | GLM `reasoning_effort` |
|---|---|---|
| `hard-max-effort` | complexity signal says `hard`, or an earlier turn ran at `max` | `max` |
| `medium-high-effort` | complexity signal says `medium` (most coding-agent tasks), or an earlier turn ran at `high` | `high` |
| `default-low-effort` | `easy`, or no verdict | `low` |

Effort only rises within a conversation: the normalizer sends the highest effort of the
earlier turns as metadata `glm_effort_floor`, which the `effort-floor-*` signals match. GLM's
template opens the prompt with the effort, so a lower effort would make llama-server process
the whole conversation again ([Performance](performance.md#reasoning-effort-and-prompt-cache)).

GLM has no image input. With an optional [vision model](vision.md), the normalizer
replaces every image with a cached text description before routing, so requests with
images are routed and answered by GLM like any other; without one, images become notes.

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
  responses remain streamed. See [Follow-up compatibility](vscode-copilot.md#follow-up-compatibility).
  Images become text descriptions or notes ([Vision model](vision.md)).
  Original and adapted requests are limited to 16 MiB; malformed chat JSON returns 400,
  oversized bodies 413, and encoded chat bodies 415. Other API bodies are unchanged.
  `/direct/v1` and `/health` bypass the normalizer. Traefik's tap
  remains ahead of normalization on both API paths; the archive uses its existing
  GenAI message representation of the original exchange and routing decision.
- `gateway/router/config.yaml` includes commented placeholders for other model
  servers and an image-input decision; images themselves need no route (see
  [Vision model](vision.md)). The router reloads edits; listener changes require `sudo -A systemctl restart glm53-gateway`.
  Setup preserves an edited copy.

## Chat archive and telemetry

`<log-dir>/otel` (default `/data/logs/otel`) contains OTLP JSON,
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

## Router management API

The router's management API listens on `127.0.0.1:8898`. Its Prometheus metrics
server can only bind all interfaces, so the gateway turns it off (`-metrics-port=0`);
router traces still reach the collector, and the Grafana dashboard charts routing from
the router's JSON log (`routing_decision` and `router_replay_complete` events) in Loki.

Gateway control (logs, restart, container status) and updating the gateway without reloading the model are described in [Operations](operations.md).
