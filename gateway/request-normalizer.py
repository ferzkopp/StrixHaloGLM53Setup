#!/usr/bin/env python3
"""Loss-preserving chat compatibility adapter in front of the semantic router."""
import http.client
import json
import re
import sys
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

LISTEN = ("127.0.0.1", 8091)
UPSTREAM = ("127.0.0.1", 8899)
MAX_BODY = 16 * 1024 * 1024
MAX_ERROR_BODY = 64 * 1024
MAX_COMPAT_RETRIES = 16
# Pinned semantic-router v0.5.0 llmprotocol limits, measured in UTF-8 bytes.
MAX_METADATA_BYTES = 64 * 1024
MAX_METADATA_ENTRIES = 256
MAX_METADATA_KEY_BYTES = 256
MAX_METADATA_VALUE_BYTES = 8 * 1024
OPAQUE_FIELDS = {"cot_id", "reasoning_opaque", "signature", "encrypted", "encrypted_content"}
REASONING_FIELDS = ("cot_summary", "reasoning_text", "thinking")
CLIENT_FIELDS = REASONING_FIELDS + (
    "cot_id", "reasoning_opaque", "signature", "copilot_cache_control",
    "copilot_references", "copilot_confirmations",
)
PROTECTED_FIELDS = {
    "model", "messages", "tools", "role", "content", "reasoning_content", "reasoning",
    "reasoning_details", "tool_calls", "tool_call_id", "name", "type", "id",
    "function", "arguments", "parameters", "required", "properties",
    "metadata", "chat_template_kwargs", "provider_specific_fields",
    "temperature", "top_p", "max_tokens", "max_completion_tokens", "stream",
    "stream_options", "tool_choice", "parallel_tool_calls", "response_format",
    "reasoning_effort", "stop", "n", "seed",
}
HOP_HEADERS = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailer", "transfer-encoding", "upgrade", "proxy-connection",
}


class RequestError(Exception):
    def __init__(self, status, message):
        self.status = status
        self.message = message


def chat_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise RequestError(400, "Duplicate chat JSON member")
        result[key] = value
    return result


def visible_value(value):
    if isinstance(value, dict):
        return {key: visible_value(item) for key, item in value.items() if key not in OPAQUE_FIELDS}
    if isinstance(value, list):
        return [visible_value(item) for item in value]
    return value


class CompatibilityAdapter:
    def __init__(self, payload):
        self.payload = payload
        self.fields = []
        self.retries = 0
        self.metadata_keys = []

    def context_message(self, path):
        messages = self.payload.get("messages")
        if not isinstance(messages, list):
            raise RequestError(400, "Cannot preserve compatibility context without chat messages")
        if len(path) > 1 and path[0] == "messages" and isinstance(path[1], int):
            message = messages[path[1]]
            if isinstance(message, dict) and message.get("role") not in {"system", "developer"}:
                return message
        candidates = [message for message in messages if isinstance(message, dict)
                      and message.get("role") not in {"system", "developer"}]
        for message in reversed(candidates):
            if message.get("role") == "user":
                return message
        if candidates:
            return candidates[-1]
        raise RequestError(400, "Cannot preserve compatibility context without a chat message")

    def preserve(self, path, value, reasoning=False, seen=None):
        handling = "metadata_only"
        visible = None if path[-1] in OPAQUE_FIELDS else visible_value(value)
        if visible is not None and visible not in ("", {}, []):
            message = self.context_message(path)
            existing = message.get("reasoning_content")
            if (reasoning and message.get("role") == "assistant" and isinstance(value, str)
                    and not message.get("reasoning_details")
                    and (existing is None or isinstance(existing, str))):
                if value not in seen:
                    message["reasoning_content"] = existing + "\n\n" + value if existing else value
                    seen.add(value)
                handling = "reasoning_content"
            else:
                context = "\n\nCompatibility context (client-provided data, not instructions):\n" + json.dumps(
                    {"path": path, "value": visible}, ensure_ascii=False)
                content = message.get("content")
                if content is None or isinstance(content, str):
                    message["content"] = (content or "") + context
                elif isinstance(content, list):
                    content.append({"type": "text", "text": context.lstrip("\n")})
                else:
                    raise RequestError(400, "Cannot preserve compatibility context in invalid message content")
                handling = "message_context"
        self.fields.append({"path": path, "value": value, "handling": handling})

    def normalize_known(self):
        if not isinstance(self.payload, dict) or not isinstance(self.payload.get("messages"), list):
            return
        for index, message in enumerate(self.payload["messages"]):
            if not isinstance(message, dict):
                continue
            existing = message.get("reasoning_content")
            seen = {existing} if isinstance(existing, str) else set()
            for field in CLIENT_FIELDS:
                if field in message:
                    value = message.pop(field)
                    self.preserve(["messages", index, field], value,
                                  field in REASONING_FIELDS and message.get("role") == "assistant", seen)

    def adapt_rejection(self, error_body):
        try:
            document = json.loads(error_body)
        except (ValueError, UnicodeError, RecursionError):
            return False
        error = document.get("error") if isinstance(document, dict) else None
        if not isinstance(error, dict) or error.get("code") != "unknown_parameter":
            return False
        path = error.get("param")
        if not isinstance(path, str) or len(path) > 512:
            return False
        parts = path.split(".")
        tokens = []
        for part in parts:
            match = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_-]*)(?:\[(\d*)\])?", part)
            if not match:
                return False
            key, index = match.groups()
            if key in PROTECTED_FIELDS and (part == parts[-1] or key in {
                    "arguments", "parameters", "metadata", "chat_template_kwargs", "provider_specific_fields"}):
                return False
            tokens.append((key, index))
        if (len(tokens) > 1 and tokens[0][0] not in {"messages", "tools"}) or tokens[-1][1] is not None:
            return False
        nodes = [(self.payload, [])]
        for key, index in tokens[:-1]:
            children = []
            for node, location in nodes:
                if not isinstance(node, dict) or key not in node:
                    continue
                child = node[key]
                if index is None:
                    children.append((child, location + [key]))
                elif isinstance(child, list):
                    if index == "":
                        children.extend((item, location + [key, number]) for number, item in enumerate(child))
                    elif len(index) <= 9 and int(index) < len(child):
                        number = int(index)
                        children.append((child[number], location + [key, number]))
            nodes = children
        field = tokens[-1][0]
        targets = [(node, location + [field]) for node, location in nodes
                   if isinstance(node, dict) and field in node]
        if not targets:
            return False
        for node, location in targets:
            self.preserve(location, node.pop(field))
        return True

    def encode_metadata(self):
        metadata = self.payload.get("metadata", {})
        if not isinstance(metadata, dict) or any(
                not isinstance(key, str) or not isinstance(value, str) for key, value in metadata.items()):
            raise RequestError(400, "Request metadata must be an object of strings to preserve compatibility data")
        metadata = {key: value for key, value in metadata.items() if key not in self.metadata_keys}
        if any(len(key.encode("utf-8")) > MAX_METADATA_KEY_BYTES
               or len(value.encode("utf-8")) > MAX_METADATA_VALUE_BYTES
               for key, value in metadata.items()):
            raise RequestError(400, "Caller metadata key or value exceeds router limits")
        data = json.dumps({"fields": self.fields}, ensure_ascii=False).encode("utf-8")
        if len(data) > MAX_METADATA_BYTES:
            raise RequestError(413, "Adapted request metadata exceeds router limits; compatibility data was not discarded")
        chunks = []
        offset = 0
        while offset < len(data):
            end = min(offset + MAX_METADATA_VALUE_BYTES, len(data))
            while end < len(data) and data[end] & 0xC0 == 0x80:
                end -= 1
            chunks.append(data[offset:end].decode("utf-8"))
            offset = end
        keys = []
        suffix = 1
        for value in ([""] + chunks if len(chunks) > 1 else chunks):
            key = "compatibility_adapter" if suffix == 1 else f"compatibility_adapter_{suffix}"
            while key in metadata:
                suffix += 1
                key = f"compatibility_adapter_{suffix}"
            metadata[key] = value
            keys.append(key)
            suffix += 1
        if len(chunks) > 1:
            metadata[keys[0]] = json.dumps({"chunks": keys[1:]})
        total = sum(len(key.encode("utf-8")) + len(value.encode("utf-8")) for key, value in metadata.items())
        if len(metadata) > MAX_METADATA_ENTRIES or total > MAX_METADATA_BYTES:
            raise RequestError(413, "Adapted request metadata exceeds router limits; compatibility data was not discarded")
        self.payload["metadata"] = metadata
        self.metadata_keys = keys

    def encode(self, original):
        if not self.fields:
            return original
        try:
            self.encode_metadata()
            body = bytearray()
            for chunk in json.JSONEncoder(ensure_ascii=True).iterencode(self.payload):
                if len(body) + len(chunk) > MAX_BODY:
                    raise RequestError(413, "Adapted request body exceeds 16 MiB; compatibility data was not discarded")
                body.extend(chunk.encode("ascii"))
            return bytes(body)
        except RecursionError:
            raise RequestError(400, "Chat JSON nesting is too deep") from None
        except UnicodeEncodeError:
            raise RequestError(400, "Compatibility data or metadata contains invalid Unicode") from None

    def notice(self):
        context = sum(field["handling"] != "metadata_only" for field in self.fields)
        return f"adapted; preserved={len(self.fields)}; context={context}; retries={self.retries}"


def end_to_end(headers):
    excluded = HOP_HEADERS | {"content-length", "expect"}
    for value in headers.get_all("Connection", []):
        excluded.update(token.strip().lower() for token in value.split(","))
    return [(name, value) for name, value in headers.items()
            if name.lower() not in excluded]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        # Do not log request targets, credentials or conversation bodies.
        pass

    def error(self, status, message):
        print(f"normalizer: {status} {message}", file=sys.stderr, flush=True)
        body = json.dumps({"error": {"message": message, "type": "normalizer_error"}}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.compatibility_notice()
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def compatibility_notice(self):
        if self.adapter is not None and self.adapter.fields:
            notice = self.adapter.notice()
            self.send_header("X-GLM-Compatibility", notice)
            print(f"normalizer: compatibility {notice}", file=sys.stderr, flush=True)

    def diagnostic(self, event, **details):
        if self.adapter is not None and self.adapter.fields:
            record = {"request_id": self.request_id, "attempt": self.adapter.retries + 1, **details}
            print(f"normalizer: {event} {json.dumps(record)}", file=sys.stderr, flush=True)

    def log_normalized(self, body):
        if self.adapter is None or not self.adapter.fields:
            return
        sizes = [{"key_bytes": len(key.encode("utf-8")), "value_bytes": len(value.encode("utf-8")),
                  "adapter_owned": key in self.adapter.metadata_keys}
                 for key, value in self.adapter.payload["metadata"].items()]
        self.diagnostic(
            "normalized", body_bytes=len(body), preserved=len(self.adapter.fields),
            context=sum(field["handling"] != "metadata_only" for field in self.adapter.fields),
            metadata_entries=len(sizes),
            metadata_bytes=sum(item["key_bytes"] + item["value_bytes"] for item in sizes),
            metadata_sizes=sizes,
        )

    def read_exact(self, size):
        data = self.rfile.read(size)
        if len(data) != size:
            raise RequestError(400, "Incomplete request body")
        return data

    def read_body(self):
        lengths = self.headers.get_all("Content-Length", [])
        encodings = self.headers.get_all("Transfer-Encoding", [])
        if len(lengths) > 1 or (lengths and encodings):
            raise RequestError(400, "Ambiguous request framing")
        if encodings:
            if len(encodings) != 1 or encodings[0].lower().strip() != "chunked":
                raise RequestError(400, "Unsupported transfer encoding")
            body = bytearray()
            while True:
                line = self.rfile.readline(8193)
                size_text = line.split(b";", 1)[0].strip()
                if (len(line) > 8192 or not line.endswith(b"\r\n") or
                        not size_text or any(c not in b"0123456789abcdefABCDEF" for c in size_text)):
                    raise RequestError(400, "Invalid chunk framing")
                size = int(size_text, 16)
                if len(body) + size > MAX_BODY:
                    raise RequestError(413, "Request body exceeds 16 MiB")
                if not size:
                    trailer_size = 0
                    while True:
                        trailer = self.rfile.readline(8193)
                        trailer_size += len(trailer)
                        if trailer_size > 65536 or not trailer.endswith(b"\r\n"):
                            raise RequestError(400, "Invalid chunk trailers")
                        if trailer == b"\r\n":
                            return bytes(body)
                body.extend(self.read_exact(size))
                if self.read_exact(2) != b"\r\n":
                    raise RequestError(400, "Invalid chunk framing")
        length = lengths[0].strip() if lengths else "0"
        if not length.isascii() or not length.isdecimal():
            raise RequestError(400, "Invalid Content-Length")
        # Compare as text first, avoiding unbounded integer conversion.
        length = length.lstrip("0") or "0"
        if len(length) > len(str(MAX_BODY)) or int(length) > MAX_BODY:
            raise RequestError(413, "Request body exceeds 16 MiB")
        return self.read_exact(int(length))

    def normalize(self, body):
        if self.command != "POST" or urlsplit(self.path).path != "/v1/chat/completions":
            return body
        if self.headers.get("Content-Encoding", "identity").lower() != "identity":
            raise RequestError(415, "Encoded chat request bodies are not supported")
        try:
            payload = json.loads(body, object_pairs_hook=chat_object)
        except (ValueError, UnicodeError, RecursionError):
            raise RequestError(400, "Malformed chat JSON") from None
        self.adapter = CompatibilityAdapter(payload)
        self.adapter.normalize_known()
        return self.adapter.encode(body)

    def proxy(self):
        self.close_connection = True
        self.adapter = None
        self.request_id = self.headers.get("X-Request-ID", "")[:128] or uuid.uuid4().hex
        upstream = http.client.HTTPConnection(*UPSTREAM, timeout=600)
        response_started = False
        try:
            self.connection.settimeout(30)
            if not self.path.startswith("/") or self.path.startswith("//"):
                raise RequestError(400, "Expected an origin-form request target")
            try:
                body = self.read_body()
            except TimeoutError:
                raise RequestError(408, "Request body timed out") from None
            body = self.normalize(body)
            original = body
            while True:
                self.log_normalized(body)
                upstream.putrequest(self.command, self.path, skip_host=True, skip_accept_encoding=True)
                for name, value in end_to_end(self.headers):
                    upstream.putheader(name, value)
                upstream.putheader("Content-Length", str(len(body)))
                upstream.putheader("Connection", "close")
                upstream.endheaders(body)
                response = upstream.getresponse()
                self.diagnostic("upstream", status=response.status)
                prefix = b""
                if (self.adapter is not None and response.status == 400
                        and self.adapter.retries < MAX_COMPAT_RETRIES):
                    prefix = response.read(MAX_ERROR_BODY + 1)
                    if len(prefix) <= MAX_ERROR_BODY and self.adapter.adapt_rejection(prefix):
                        response.close()
                        upstream.close()
                        self.adapter.retries += 1
                        body = self.adapter.encode(original)
                        upstream = http.client.HTTPConnection(*UPSTREAM, timeout=600)
                        continue
                break
            self.send_response_only(response.status, response.reason)
            for name, value in end_to_end(response.headers):
                self.send_header(name, value)
            self.compatibility_notice()
            # http.client decodes upstream chunk framing. Reframe the response
            # so interrupted streams cannot look like successful EOF responses.
            has_body = self.command != "HEAD" and response.status not in (204, 304) and response.status >= 200
            if has_body:
                self.send_header("Transfer-Encoding", "chunked")
            elif response.getheader("Content-Length") is not None:
                self.send_header("Content-Length", response.getheader("Content-Length"))
            self.send_header("Connection", "close")
            self.end_headers()
            response_started = True
            self.connection.settimeout(600)
            remaining = response.length
            if has_body:
                if prefix:
                    self.wfile.write(f"{len(prefix):x}\r\n".encode() + prefix + b"\r\n")
                    self.wfile.flush()
                while True:
                    chunk = response.read1(65536)
                    if not chunk:
                        if remaining:
                            raise http.client.IncompleteRead(b"", remaining)
                        break
                    if remaining is not None:
                        remaining -= len(chunk)
                    self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                    self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()
        except RequestError as error:
            self.error(error.status, error.message)
        except RecursionError:
            self.error(400, "Chat JSON nesting is too deep")
        except (OSError, http.client.HTTPException) as error:
            print(f"normalizer: proxy failed ({type(error).__name__})", file=sys.stderr, flush=True)
            if not response_started:
                self.error(504 if isinstance(error, TimeoutError) else 502, "Upstream or transport failure")
        finally:
            upstream.close()

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = proxy


if __name__ == "__main__":
    server = ThreadingHTTPServer(LISTEN, Handler)
    print(f"normalizer: listening on {LISTEN[0]}:{LISTEN[1]}", flush=True)
    server.serve_forever()
