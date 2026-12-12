#!/usr/bin/env python3
"""Post-reboot endpoint test: service state, health, authentication, a short chat
completion, and reachability of the localhost, LAN and Tailscale URLs.
Usage: python3 check-endpoint.py [--wait SECONDS]   (default: wait up to 300 s for loading)
"""
import argparse
import ipaddress
import json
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


def request(url, key=None, body=None, timeout=10):
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data, headers), timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()
    except (urllib.error.URLError, OSError) as error:
        return None, str(getattr(error, "reason", error)).encode()


def listen_host():
    for line in (ROOT / "server.env").read_text().splitlines():
        if line.startswith("GLM_HOST="):
            return line.split("=", 1)[1].strip()
    return "127.0.0.1"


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


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--wait", type=int, default=300, help="seconds to wait for model loading")
    args = parser.parse_args()
    local = f"http://127.0.0.1:{PORT}"

    state = subprocess.run(["systemctl", "is-active", "glm53"], capture_output=True, text=True)
    report(state.stdout.strip() in ("active", "activating"),
           f"glm53 service is {state.stdout.strip() or 'unknown'}")

    deadline = time.monotonic() + args.wait
    while True:
        status, _ = request(f"{local}/health")
        if status == 200 or time.monotonic() >= deadline:
            break
        print(f"       waiting for the model to load (health: {status or 'no answer'})...", flush=True)
        time.sleep(5)
    report(status == 200, f"{local}/health answers {status or 'nothing'}")
    if status != 200:
        print("See: journalctl -u glm53 -n 50 --no-pager")
        return 1

    key = (ROOT / "api-key").read_text().strip()
    status, _ = request(f"{local}/v1/models")
    report(status == 401, f"request without API key is rejected ({status})")
    status, body = request(f"{local}/v1/models", key=key)
    ids = [m.get("id") for m in json.loads(body).get("data", [])] if status == 200 else []
    report(MODEL in ids, f"authenticated /v1/models lists {MODEL} ({status})")

    started = time.monotonic()
    status, body = request(f"{local}/v1/chat/completions", key=key, timeout=600, body={
        "model": MODEL,
        "messages": [{"role": "user", "content": "What is 17 times 23? Answer with the number."}],
        "max_tokens": 1024,
        "chat_template_kwargs": {"reasoning_effort": "low"},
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

    host = listen_host()
    urls = [("localhost", f"{local}/v1")]
    if host == "127.0.0.1":
        print("\nLAN and Tailscale access are disabled (GLM_HOST=127.0.0.1 in server.env).")
    else:
        urls += [(f"LAN ({name})", f"http://{ip}:{PORT}/v1") for name, ip in lan_addresses()]
        dns_name, tailscale_ips = tailscale_names()
        if dns_name:
            urls.append(("Tailscale (MagicDNS)", f"http://{dns_name}:{PORT}/v1"))
        urls += [("Tailscale", f"http://{ip}:{PORT}/v1") for ip in tailscale_ips]
        if not dns_name and not tailscale_ips:
            print("\nTailscale is not installed or not connected; no tailnet URL.")
        for label, url in urls[1:]:
            status, _ = request(url.removesuffix("/v1") + "/health", timeout=5)
            report(status == 200, f"{label} URL answers /health ({status or 'unreachable'})")

    print(f"\nEndpoint URLs (OpenAI-compatible, model {MODEL}):")
    for label, url in urls:
        print(f"  {label:<24} {url}")
    print(f"API key file: {ROOT / 'api-key'}  (send as 'Authorization: Bearer <key>')")
    print(f"Example: curl -H \"Authorization: Bearer $(cat {ROOT / 'api-key'})\" {urls[-1][1]}/models")
    if host != "127.0.0.1":
        print("Remote URLs were tested from this host; client firewalls and routing may still differ.")
        print("LAN traffic is plain HTTP; prefer the Tailscale URL on untrusted networks.")

    print(f"\n{'All checks passed.' if not failures else f'{len(failures)} check(s) failed.'}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
