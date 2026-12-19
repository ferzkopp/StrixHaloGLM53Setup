# Monitoring: Grafana, Prometheus and Loki

The gateway includes a monitoring stack. Only Grafana is published, at
`http://<host>.<tailnet>.ts.net:8000/grafana/`, under the same rules as the API: tailnet
and localhost clients only. Everything else listens on loopback.

Example Grafana monitoring dashboard showing model throughput, gateway traffic,
memory usage and GPU telemetry:

![GLM-5.3-Flash monitoring dashboard on Strix Halo](MonitoringDashboard.png)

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
| GLM-5.3 on Strix Halo | Decode and prompt speed, MTP draft acceptance, token rates, llama-server queue, gateway requests and p95 latency by route; semantic router (from its JSON log in Loki): requests per decision, effort mix (low, high, max), routing overhead, schema rejections and failures, image descriptions (described, cached, unavailable, average time), Vela's easy/medium/hard confidences per request, duration and tokens per decision, and a routing log; effort per conversation (from the request normalizer's `effort` records): starting effort, effort promotions (low → high, high → max), share of later turns promoted, prompt cache reuse, and starts, promotions and reused versus processed prompt tokens over time; GTT use, available RAM, swap, memory pressure, GPU busy, power and temperature, CPU and disk; logs: journald warnings and errors, llama-server, each gateway container, Traefik 4xx/5xx, kernel (amdgpu, OOM), SSH and Tailscale |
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
