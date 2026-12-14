"""Traefik forwardAuth service that supplies backend keys for tailnet clients.

The tailnet is the security boundary: Traefik listens only on the Tailscale address and
loopback and admits only Tailscale (100.64.0.0/10) and localhost clients, which send no
keys. For each admitted request Traefik calls this service and copies the returned
Authorization header into the forwarded request, replacing any value from the client:
  /model  the model API key, checked by the router and llama-server (/v1, /direct/v1)
  /vanta  the VantaMCPd HTTP token, checked by VantaMCPd (/mcp)
The service rechecks the client address that Traefik reports. Keys are read once at
startup (restart the gateway after rotating them) and are never logged.
"""
import ipaddress
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LISTEN = ("127.0.0.1", 8093)
KEY_FILES = {
    "/model": os.environ.get("MODEL_KEY_FILE", "/run/secrets/api-key"),
    "/vanta": os.environ.get("VANTA_TOKEN_FILE", "/run/secrets/vanta-token"),
}
REQUIRED = {"/model"}
ALLOWED_CLIENTS = [ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("127.0.0.0/8")]
TOKEN_PATTERN = re.compile(rb"[\x21-\x7e]+")


def load_key(path, required=True):
    """Return the key in path, or None for an optional empty file (feature disabled)."""
    with open(path, "rb") as handle:
        key = handle.read().strip()
    if not key and not required:
        return None
    if not TOKEN_PATTERN.fullmatch(key):
        raise ValueError(f"{path} must contain one printable token without spaces")
    return key


def client_allowed(forwarded_for):
    """Check the client address Traefik reports (the last X-Forwarded-For entry)."""
    if not forwarded_for:
        return False
    try:
        address = ipaddress.ip_address(forwarded_for.rsplit(",", 1)[-1].strip())
    except ValueError:
        return False
    if address.version == 6 and address.ipv4_mapped:
        address = address.ipv4_mapped
    return any(address in network for network in ALLOWED_CLIENTS)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def reply(self, status, key=None, message=b""):
        self.send_response(status)
        if key is not None:
            self.send_header("Authorization", "Bearer " + key.decode("ascii"))
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(message)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(message)

    def inject(self):
        route = self.path.split("?", 1)[0]
        forwarded_for = self.headers.get("X-Forwarded-For", "")
        if route not in self.server.keys:
            self.reply(404, message=b"unknown key route\n")
        elif not client_allowed(forwarded_for):
            self.reply(403, message=b"tailnet or localhost clients only\n")
            print(f"key-injector: refused {route} for client {forwarded_for[:64]!r}", flush=True)
        elif self.server.keys[route] is None:
            self.reply(503, message=b"not configured\n")
        else:
            self.reply(200, key=self.server.keys[route])

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = inject


if __name__ == "__main__":
    keys = {}
    for route, path in KEY_FILES.items():
        try:
            keys[route] = load_key(path, required=route in REQUIRED)
        except (OSError, ValueError) as error:
            print(f"key-injector: cannot read the key for {route}: {error}", file=sys.stderr, flush=True)
            sys.exit(1)
    server = ThreadingHTTPServer(LISTEN, Handler)
    server.keys = keys
    enabled = ", ".join(route for route, key in keys.items() if key is not None)
    print(f"key-injector: listening on {LISTEN[0]}:{LISTEN[1]} ({enabled})", flush=True)
    server.serve_forever()
