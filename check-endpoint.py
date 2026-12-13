#!/usr/bin/env python3
"""Post-reboot endpoint test: service state, health, authentication, a short chat
completion, and reachability of the localhost, LAN and Tailscale URLs. With the gateway
(gateway/gateway.env present) it also checks glm53-gateway, the routing decision, the
unrouted /direct path and the OpenTelemetry chat archive. With --tailscale-only it checks
that LAN addresses reject API requests while Tailscale addresses pass. With --with-vanta it
checks the /mcp and /vanta/ routes to VantaMCPd.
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


def tailscale_names():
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


def check_vanta(base, token_file):
    try:
        token = Path(token_file).read_text().strip()
    except OSError as error:
        report(False, f"Vanta token {token_file} is readable ({error.strerror})")
        return
    status, _, headers = request(f"{base}/mcp", body={}, with_headers=True)
    report(status == 401 and "Bearer" in headers.get("WWW-Authenticate", ""),
           f"/mcp without the Vanta token is rejected ({status})")
    initialize = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "check-endpoint", "version": "1"}}}
    status, body, headers = request(f"{base}/mcp", key=token, body=initialize, with_headers=True,
                                    headers={"Accept": "application/json, text/event-stream"})
    report(status == 200 and b'"vantamcpd"' in body, f"/mcp initialize reaches VantaMCPd ({status})")
    if headers.get("Mcp-Session-Id"):
        request(f"{base}/mcp", key=token, method="DELETE",
                headers={"Mcp-Session-Id": headers["Mcp-Session-Id"]})
    status, _ = request(f"{base}/vanta/")
    report(status == 401, f"/vanta/ without credentials is rejected ({status})")
    basic = "Basic " + base64.b64encode(b"vanta:" + token.encode()).decode()
    status, body = request(f"{base}/vanta/api/summary", headers={"Authorization": basic})
    report(status == 200 and b'"nodes"' in body, f"/vanta/ dashboard answers with Basic credentials ({status})")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--wait", type=int, default=300, help="seconds to wait for model loading")
    args = parser.parse_args()
    server = read_env(ROOT / "server.env")
    gateway = read_env(ROOT / "gateway" / "gateway.env")
    backend = f"http://127.0.0.1:{server.get('GLM_PORT', PORT)}"
    local = f"http://127.0.0.1:{PORT}"
    host = gateway.get("GLM_PUBLIC_HOST") if gateway else server.get("GLM_HOST", "127.0.0.1")
    tailscale_only = gateway.get("GLM_ACCESS") == "tailscale"
    vanta = gateway.get("GLM_VANTA") == "1"

    units = ["glm53", "glm53-gateway"] if gateway else ["glm53"]
    for unit in units:
        state = subprocess.run(["systemctl", "is-active", unit], capture_output=True, text=True)
        report(state.stdout.strip() in ("active", "activating"), f"{unit} service is {state.stdout.strip() or 'unknown'}")

    deadline = time.monotonic() + args.wait
    status = wait_for(f"{backend}/health", deadline, "the model to load")
    report(status == 200, f"{backend}/health (llama-server) answers {status or 'nothing'}")
    if status != 200:
        print("See: journalctl -u glm53 -n 50 --no-pager")
        return 1
    if gateway:
        # The router downloads its decision model on first start.
        status = wait_for("http://127.0.0.1:8899/ready", max(deadline, time.monotonic() + 600), "the semantic router")
        report(status == 200, f"semantic router /ready answers {status or 'nothing'}")
        router_ok = status == 200
        status, _ = request(f"{local}/health")
        report(status == 200, f"{local}/health through Traefik answers {status or 'nothing'}")
        if not router_ok or status != 200:
            print("See: journalctl -u glm53-gateway -n 80 --no-pager")
            return 1

    key = (ROOT / "api-key").read_text().strip()
    status, _ = request(f"{local}/v1/models")
    report(status == 401, f"request without API key is rejected ({status})")
    models_url = f"{local}/direct/v1/models" if gateway else f"{local}/v1/models"
    status, body = request(models_url, key=key)
    ids = [m.get("id") for m in json.loads(body).get("data", [])] if status == 200 else []
    report(MODEL in ids, f"authenticated {models_url} lists {MODEL} ({status})")

    marker = "check-" + secrets.token_hex(6)
    messages = [{"role": "user", "content": f"What is 17 times 23? Answer with the number. ({marker})"}]
    if gateway:
        messages = [
            {"role": "user", "content": "Please answer the next arithmetic question."},
            {"role": "assistant", "content": "Ready.", "cot_id": "copilot-compatibility-check",
             "cot_summary": "The user will ask an arithmetic question.",
             "client_context": {"text": "Continue with the arithmetic request."}},
        ] + messages
    started = time.monotonic()
    status, body, headers = request(f"{local}/v1/chat/completions", key=key, timeout=600, with_headers=True, body={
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
    report("391" in answer, f"chat completion answers 17 x 23 = 391 ({status}: {answer.strip()[:60]!r})")
    if gateway:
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

    urls = [("localhost", f"{local}/v1")]
    if host == "127.0.0.1":
        print("\nLAN and Tailscale access are disabled (local-only listen address).")
    else:
        lan = [(f"LAN ({name})", f"http://{ip}:{PORT}/v1") for name, ip in lan_addresses()]
        dns_name, tailscale_ips = tailscale_names()
        tailnet = [("Tailscale (MagicDNS)", f"http://{dns_name}:{PORT}/v1")] if dns_name else []
        tailnet += [("Tailscale", f"http://{ip}:{PORT}/v1") for ip in tailscale_ips]
        if not tailnet and tailscale_only:
            report(False, "Tailscale is not connected; --tailscale-only leaves no remote URL")
        elif not tailnet:
            print("\nTailscale is not installed or not connected; no tailnet URL.")
        for label, url in lan + tailnet:
            status, _ = request(url.removesuffix("/v1") + "/health", timeout=5)
            report(status == 200, f"{label} URL answers /health ({status or 'unreachable'})")
        if tailscale_only:
            for label, url in lan:
                status, _ = request(f"{url}/models", timeout=5)
                report(status == 403, f"{label} URL rejects API requests ({status or 'unreachable'}; --tailscale-only)")
            for label, url in tailnet:
                status, _ = request(f"{url}/models", timeout=5)
                report(status == 401, f"{label} URL passes the Tailscale allowlist ({status or 'unreachable'} without key)")
            urls += tailnet
        else:
            urls += lan + tailnet
        if vanta:
            for (label, url), expected in [(entry, 403) for entry in lan] + [(entry, 401) for entry in tailnet]:
                status, _ = request(url.removesuffix("/v1") + "/mcp", body={}, timeout=5)
                report(status == expected, f"{label} /mcp answers {status or 'unreachable'} without key "
                       f"(expected {expected}: Vanta is Tailscale-only)")

    print(f"\nEndpoint URLs (OpenAI-compatible, model {MODEL}):")
    for label, url in urls:
        print(f"  {label:<24} {url}")
    print(f"API key file: {ROOT / 'api-key'}  (send as 'Authorization: Bearer <key>')")
    print(f"Example: curl -H \"Authorization: Bearer $(cat {ROOT / 'api-key'})\" {urls[-1][1]}/models")
    if gateway:
        print("Each /v1 URL routes the reasoning effort per request; replace /v1 with /direct/v1")
        print("to keep the effort the client sends. Chat archive: "
              f"{Path(gateway.get('GLM_LOG_DIR', '/data/logs')) / 'otel' / 'chat.jsonl'}")
    if vanta and host != "127.0.0.1" and dns_name:
        print(f"\nVantaMCPd (key: {gateway.get('VANTA_TOKEN_FILE')}):")
        print(f"  MCP endpoint             http://{dns_name}:{PORT}/mcp   (Authorization: Bearer <key>)")
        print(f"  Dashboard                http://{dns_name}:{PORT}/vanta/   (any user, key as password)")
        print(f'  Vanta inventory: "monitoring": {{"trustedOrigins": ["http://{dns_name}:{PORT}"], '
              f'"publicUrl": "http://{dns_name}:{PORT}/vanta/"}}')
    if host != "127.0.0.1":
        print("Remote URLs were tested from this host; client firewalls and routing may still differ.")
        if tailscale_only:
            print("LAN addresses answer /health only (--tailscale-only); use a Tailscale URL.")
        else:
            print("LAN traffic is plain HTTP; prefer the Tailscale URL on untrusted networks.")

    print(f"\n{'All checks passed.' if not failures else f'{len(failures)} check(s) failed.'}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
