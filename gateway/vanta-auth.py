"""Traefik forwardAuth check for the VantaMCPd routes (/mcp and /vanta/).

Accepts the daemon's HTTP token as `Authorization: Bearer <token>` (MCP clients) or as
the password of HTTP Basic authentication with any user name (browsers, which reuse
Basic credentials for the dashboard's fetch and EventSource requests). Credentials are
never logged. The token file is read once; restart after rotating it.
"""
import base64
import binascii
import hmac
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LISTEN = ("127.0.0.1", 8093)
TOKEN_FILE = os.environ.get("VANTA_TOKEN_FILE", "/run/secrets/vanta-token")
MAX_HEADER = 4096


def load_token(path):
    with open(path, "rb") as handle:
        token = handle.read().strip()
    if not token:
        raise ValueError(f"{path} is empty")
    return token


def credential(header):
    """Return the presented token from an Authorization header, or None."""
    if not header or len(header) > MAX_HEADER:
        return None
    scheme, _, value = header.strip().partition(" ")
    value = value.strip()
    if scheme.lower() == "bearer" and value:
        return value.encode()
    if scheme.lower() == "basic" and value:
        try:
            decoded = base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError):
            return None
        _, sep, password = decoded.partition(b":")
        return password if sep and password else None
    return None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def check(self):
        presented = credential(self.headers.get("Authorization"))
        if presented is not None and hmac.compare_digest(presented, self.server.token):
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        uri = self.headers.get("X-Forwarded-Uri", "")
        if uri.startswith("/mcp"):
            challenge = 'Bearer realm="vanta"'
        else:
            challenge = 'Basic realm="vanta", charset="UTF-8"'
        body = b"authentication required\n"
        self.send_response(401)
        self.send_header("WWW-Authenticate", challenge)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)
        print(f"vanta-auth: rejected {self.headers.get('X-Forwarded-Method', self.command)} "
              f"{uri.split('?', 1)[0][:200]}", flush=True)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = check


if __name__ == "__main__":
    try:
        token = load_token(TOKEN_FILE)
    except (OSError, ValueError) as error:
        print(f"vanta-auth: cannot read the Vanta token: {error}", file=sys.stderr, flush=True)
        sys.exit(1)
    server = ThreadingHTTPServer(LISTEN, Handler)
    server.token = token
    print(f"vanta-auth: listening on {LISTEN[0]}:{LISTEN[1]}", flush=True)
    server.serve_forever()
