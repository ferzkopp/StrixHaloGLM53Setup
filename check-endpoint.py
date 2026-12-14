#!/usr/bin/env python3
"""Post-reboot endpoint test: service state, health, a short chat completion through the
gateway, the routing decision, the unrouted /direct path and the OpenTelemetry chat archive.
It also checks the security boundary: clients need no key (the gateway adds it), the
backends still reject requests without their key, the gateway listens only on the
Tailscale address and loopback, and LAN addresses refuse connections. With --with-vanta
it checks the /mcp and /vanta/ routes to VantaMCPd. It checks the monitoring stack too:
Grafana's anonymous read-only access and admin login, Prometheus targets, and the logs in Loki.
Usage: python3 check-endpoint.py [--wait SECONDS]   (default: wait up to 300 s for loading)
"""
import argparse
import base64
import ipaddress
import json
import secrets
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PORT = 8000
MODEL = "glm-5.3-flash"
CONTAINER_PREFIXES = ("lo", "docker", "br-", "veth", "virbr", "tailscale", "cni", "flannel")
# Ports of the model, gateway, VantaMCPd and monitoring; only Traefik (8000) may listen
# beyond loopback.
SERVICE_PORTS = {8000, 8001, 8090, 8091, 8093, 8092, 7420, 8898, 8899, 9190, 4317, 4318, 4320,
                 3000, 9090, 3100, 9096, 7946, 12345, 9100, 9101}
failures = []


def report(ok, message):
    print(f"[{'PASS' if ok else 'FAIL'}] {message}")
    if not ok:
        failures.append(message)


def request(url, key=None, body=None, timeout=10, with_headers=False, headers=None, method=None):
    headers = {"Content-Type": "application/json", **(headers or {})}
    if key:
        headers["Authorization"] = "Bearer " + key
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data, headers, method=method),
                                    timeout=timeout) as r:
            result = r.status, r.read(), r.headers
    except urllib.error.HTTPError as error:
        result = error.code, error.read(), error.headers
    except (urllib.error.URLError, OSError) as error:
        result = None, str(getattr(error, "reason", error)).encode(), {}
    return result if with_headers else result[:2]


def read_env(path):
    values = {}
    if path.is_file():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                name, value = line.split("=", 1)
                values[name.strip()] = value.strip()
    return values


def wait_for(url, deadline, label):
    while True:
        status, _ = request(url)
        if status == 200 or time.monotonic() >= deadline:
            return status
        print(f"       waiting for {label} (status: {status or 'no answer'})...", flush=True)
        time.sleep(5)


def find_archived(log_dir, marker, deadline):
    while time.monotonic() < deadline:
        for path in sorted(log_dir.glob("chat*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:2]:
            with path.open(errors="replace") as handle:
                if any(marker in line for line in handle):
                    return path
        time.sleep(2)
    return None


def lan_addresses():
    result = subprocess.run(["ip", "-4", "-j", "addr", "show"], capture_output=True, text=True)
    if result.returncode:
        return []
    return [(link["ifname"], info["local"])
            for link in json.loads(result.stdout)
            if not link["ifname"].startswith(CONTAINER_PREFIXES)
            for info in link.get("addr_info", [])
            if not ipaddress.ip_address(info["local"]).is_loopback]


def tailscale_status():
    if not shutil.which("tailscale"):
        return None, []
    result = subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True)
    if result.returncode:
        return None, []
    status = json.loads(result.stdout)
    if status.get("BackendState") != "Running":
        return None, []
    self = status.get("Self") or {}
    ipv4 = [ip for ip in self.get("TailscaleIPs") or [] if ipaddress.ip_address(ip).version == 4]
    return (self.get("DNSName") or "").rstrip(".") or None, ipv4


def exposed_listeners(tailscale_ip):
    """Return service listeners on anything but loopback (and, for port 8000, the Tailscale IP)."""
    result = subprocess.run(["ss", "-ltnH"], capture_output=True, text=True)
    if result.returncode:
        return None
    exposed = []
    for line in result.stdout.splitlines():
        fields = line.split()
        if len(fields) < 4:
            continue
        host, _, port = fields[3].rpartition(":")
        host = host.split("%", 1)[0].strip("[]")
        if not port.isdigit() or int(port) not in SERVICE_PORTS:
            continue
        if host in ("*", "0.0.0.0", "::"):
            exposed.append(fields[3])
        elif not ipaddress.ip_address(host).is_loopback and not (int(port) == PORT and host == tailscale_ip):
            exposed.append(fields[3])
    return exposed


def check_vanta(local, token_file):
    initialize = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "check-endpoint", "version": "1"}}}
    accept = {"Accept": "application/json, text/event-stream"}
    status, _ = request("http://127.0.0.1:8092/mcp", body=initialize, headers=accept)
    report(status == 401, f"VantaMCPd itself rejects /mcp without its token ({status})")
    if not token_file or not Path(token_file).is_file():
        report(False, f"Vanta token file {token_file or '(unset)'} exists")
    status, body, headers = request(f"{local}/mcp", body=initialize, with_headers=True, headers=accept)
    report(status == 200 and b'"vantamcpd"' in body,
           f"/mcp initialize reaches VantaMCPd without a client token ({status})")
    if headers.get("Mcp-Session-Id"):
        request(f"{local}/mcp", method="DELETE", headers={"Mcp-Session-Id": headers["Mcp-Session-Id"]})
    status, body = request(f"{local}/vanta/api/summary")
    report(status == 200 and b'"nodes"' in body, f"/vanta/ dashboard answers without credentials ({status})")


def check_monitoring(local, vanta_logs):
    grafana = f"{local}/grafana"
    status, _ = request(f"{grafana}/api/health")
    report(status == 200, f"Grafana answers at {grafana}/ ({status})")
    status, body = request(f"{grafana}/api/search?type=dash-db")
    uids = {item.get("uid") for item in json.loads(body)} if status == 200 else set()
    expected = {"glm53-overview"} | ({"vanta"} if vanta_logs else set())
    report(expected <= uids, f"anonymous visitors see the provisioned dashboards ({', '.join(sorted(uids)) or status})")
    status, _ = request(f"{grafana}/api/dashboards/db", body={"dashboard": {"title": "check"}})
    report(status in (401, 403), f"anonymous visitors cannot edit dashboards ({status})")
    password_file = ROOT / "grafana-admin-password"
    if password_file.is_file():
        basic = base64.b64encode(b"admin:" + password_file.read_text().strip().encode()).decode()
        status, body = request(f"{grafana}/api/user", headers={"Authorization": "Basic " + basic})
        report(status == 200 and json.loads(body).get("isGrafanaAdmin") is True,
               f"Grafana admin login works with {password_file.name} ({status})")
    else:
        report(False, f"{password_file} exists")

    status, body = request("http://127.0.0.1:9090/api/v1/targets")
    targets = json.loads(body)["data"]["activeTargets"] if status == 200 else []
    down = [t["labels"].get("job", "?") for t in targets if t.get("health") != "up"]
    report(bool(targets) and not down, f"Prometheus scrapes {len(targets)} targets"
           + (f" (down: {', '.join(down)})" if down else ""))
    status, body = request("http://127.0.0.1:9090/api/v1/query?query=count(traefik_entrypoint_requests_total)")
    result = json.loads(body)["data"]["result"] if status == 200 else []
    report(bool(result), "Prometheus receives Traefik metrics from the collector (OTLP)")

    status, body = request("http://127.0.0.1:3100/loki/api/v1/label/service_name/values?since=24h")
    services = set(json.loads(body).get("data") or []) if status == 200 else set()
    expected = {"glm53", "glm53-gateway", "traefik"} | ({"vanta"} if vanta_logs else set())
    report(expected <= services, f"Loki has journald, Traefik{' and Vanta' if vanta_logs else ''} logs "
           f"({', '.join(sorted(services)) or status})")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--wait", type=int, default=300, help="seconds to wait for model loading")
    args = parser.parse_args()
    server = read_env(ROOT / "server.env")
    gateway = read_env(ROOT / "gateway" / "gateway.env")
    if not gateway.get("GLM_TAILSCALE_IP"):
        print("gateway/gateway.env has no GLM_TAILSCALE_IP; rerun setup.sh.")
        return 1
    backend = f"http://127.0.0.1:{server.get('GLM_PORT', 8001)}"
    local = f"http://127.0.0.1:{PORT}"
    bound_ip = gateway["GLM_TAILSCALE_IP"]
    vanta = gateway.get("GLM_VANTA") == "1"

    for unit in ("glm53", "glm53-gateway"):
        state = subprocess.run(["systemctl", "is-active", unit], capture_output=True, text=True)
        report(state.stdout.strip() in ("active", "activating"), f"{unit} service is {state.stdout.strip() or 'unknown'}")

    deadline = time.monotonic() + args.wait
    status = wait_for(f"{backend}/health", deadline, "the model to load")
    report(status == 200, f"{backend}/health (llama-server) answers {status or 'nothing'}")
    if status != 200:
        print("See: journalctl -u glm53 -n 50 --no-pager")
        return 1
    # The router downloads its decision model on first start.
    status = wait_for("http://127.0.0.1:8899/ready", max(deadline, time.monotonic() + 600), "the semantic router")
    report(status == 200, f"semantic router /ready answers {status or 'nothing'}")
    router_ok = status == 200
    status, _ = request(f"{local}/health")
    report(status == 200, f"{local}/health through Traefik answers {status or 'nothing'}")
    if not router_ok or status != 200:
        print("See: journalctl -u glm53-gateway -n 80 --no-pager")
        return 1

    status, _ = request(f"{backend}/v1/models")
    report(status == 401, f"llama-server itself rejects requests without the model key ({status})")
    status, body = request(f"{local}/direct/v1/models", key="not-the-key")
    ids = [m.get("id") for m in json.loads(body).get("data", [])] if status == 200 else []
    report(MODEL in ids, f"gateway replaces the client's key: /direct/v1/models lists {MODEL} ({status})")

    marker = "check-" + secrets.token_hex(6)
    messages = [
        {"role": "user", "content": "Please answer the next arithmetic question."},
        {"role": "assistant", "content": "Ready.", "cot_id": "copilot-compatibility-check",
         "cot_summary": "The user will ask an arithmetic question.",
         "client_context": {"text": "Continue with the arithmetic request."}},
        {"role": "user", "content": f"What is 17 times 23? Answer with the number. ({marker})"},
    ]
    started = time.monotonic()
    status, body, headers = request(f"{local}/v1/chat/completions", timeout=600, with_headers=True, body={
        "model": MODEL,
        "messages": messages,
        "max_tokens": 1024,
        "reasoning_effort": "low",
    })
    elapsed = time.monotonic() - started
    answer = ""
    if status == 200:
        reply = json.loads(body)
        answer = reply["choices"][0]["message"].get("content") or ""
        speed = (reply.get("timings") or {}).get("predicted_per_second")
        if speed:
            print(f"       {elapsed:.1f} s, decode {speed:.1f} tokens/s")
    report("391" in answer, f"keyless chat completion answers 17 x 23 = 391 ({status}: {answer.strip()[:60]!r})")
    compatibility = headers.get("X-GLM-Compatibility", "")
    report(status == 200 and all(part in compatibility for part in (
        "preserved=3", "context=2", "retries=1",
    )), f"loss-preserving compatibility adapter reports {compatibility!r} ({status})")
    decision = headers.get("x-vsr-selected-decision")
    report(bool(decision), f"semantic router chose decision {decision!r}")
    log_dir = Path(gateway.get("GLM_LOG_DIR", "/data/logs")) / "otel"
    path = find_archived(log_dir, marker, time.monotonic() + 30)
    report(path is not None, f"chat archive recorded the exchange ({path or log_dir})")
    if vanta:
        check_vanta(local, gateway.get("VANTA_TOKEN_FILE", ""))
    check_monitoring(local, vanta and gateway.get("VANTA_LOG_DIR"))

    exposed = exposed_listeners(bound_ip)
    report(exposed == [], f"model, gateway and Vanta ports listen only on loopback and {bound_ip}:{PORT}"
           + (f" (also: {', '.join(exposed)})" if exposed else ""))
    dns_name, tailscale_ips = tailscale_status()
    report(bound_ip in tailscale_ips, f"Traefik's address {bound_ip} is this host's Tailscale address "
           f"({', '.join(tailscale_ips) or 'Tailscale not running'}; rerun setup.sh if it changed)")
    tailnet = [("Tailscale (MagicDNS)", f"http://{dns_name}:{PORT}")] if dns_name else []
    tailnet += [("Tailscale", f"http://{ip}:{PORT}") for ip in tailscale_ips]
    for label, url in tailnet:
        status, _ = request(f"{url}/v1/models", timeout=10)
        report(status == 200, f"{label} URL serves /v1/models without a client key ({status or 'unreachable'})")
        if vanta:
            status, _ = request(f"{url}/vanta/api/summary", timeout=10)
            report(status == 200, f"{label} URL serves the Vanta dashboard ({status or 'unreachable'})")
        status, _ = request(f"{url}/grafana/api/health", timeout=10)
        report(status == 200, f"{label} URL serves Grafana ({status or 'unreachable'})")
    for name, ip in lan_addresses():
        status, reason = request(f"http://{ip}:{PORT}/health", timeout=5)
        report(status is None, f"LAN ({name}) {ip}:{PORT} refuses connections "
               f"({status or reason.decode(errors='replace')[:40]})")

    print(f"\nEndpoint URLs (OpenAI-compatible, model {MODEL}; no API key needed):")
    for label, url in [("localhost", local)] + tailnet:
        print(f"  {label:<24} {url}/v1")
    print("Each /v1 URL routes the reasoning effort per request; replace /v1 with /direct/v1")
    print("to keep the effort the client sends. Chat archive: "
          f"{log_dir / 'chat.jsonl'}")
    if vanta and tailnet:
        base = tailnet[0][1]
        print("\nVantaMCPd (no client token needed):")
        print(f"  MCP endpoint             {base}/mcp")
        print(f"  Dashboard                {base}/vanta/")
        print(f'  Vanta inventory: "monitoring": {{"trustedOrigins": ["{base}"], '
              f'"publicUrl": "{base}/vanta/"}}')
    if tailnet:
        print(f"\nGrafana: {tailnet[0][1]}/grafana/  (read-only without login; admin password in "
              f"{ROOT / 'grafana-admin-password'})")
    print("Tailnet URLs were tested from this host; Tailscale ACLs decide which devices reach them.")

    print(f"\n{'All checks passed.' if not failures else f'{len(failures)} check(s) failed.'}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
