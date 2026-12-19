# Operations

Service control, gateway updates, tests and rollback for an installed system. Paths use the default install directory `/data/glm53`; replace it with yours.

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

## Gateway control

```bash
journalctl -u glm53-gateway -f
sudo -A systemctl restart glm53-gateway
cd /data/glm53/gateway && docker compose --env-file gateway.env ps   # your install directory
```

## Update the gateway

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
[security model](security.md) or the [monitoring stack](monitoring.md)
need one setup rerun instead, which updates `gateway.env`, the gateway unit, the Grafana
password and the state directories.

## Update the router configuration

Setup keeps an edited `gateway/router/config.yaml`, so install a changed
`gateway/router-config.yaml` yourself after merging any local edits. The router reloads it
within seconds; `/api/v1/config/hash` shows the active version:

```bash
install -m 0644 gateway/router-config.yaml /data/glm53/gateway/router/config.yaml
curl -s http://127.0.0.1:8898/api/v1/config/hash
```

The `effort-floor-*` signals and decisions in it work with the request normalizer's effort
floor ([Performance](performance.md#reasoning-effort-and-prompt-cache)); update both together.

## Regression tests

The gateway's Python components have unit tests that need neither Docker nor inference:

```bash
python3 -m unittest discover -s gateway -p 'test_*.py'
```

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
