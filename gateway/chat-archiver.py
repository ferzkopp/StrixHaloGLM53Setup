#!/usr/bin/env python3
"""Chat archive: turns Traefik tap records into OpenTelemetry GenAI log records.

Traefik's tap middleware POSTs a request record and a response record per exchange
(same id). This service pairs them, rebuilds streamed (SSE) answers, drops
credentials, and sends one `gen_ai.client.inference.operation.details` log record per
chat exchange to the OpenTelemetry Collector (OTLP/HTTP JSON), which writes the
bounded archive files. Standard library only.
"""
import base64
import calendar
import gzip
import json
import os
import queue
import socket
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LISTEN = os.environ.get("ARCHIVER_LISTEN", "127.0.0.1:8090")
OTLP_URL = os.environ.get("ARCHIVER_OTLP_LOGS_URL", "http://127.0.0.1:4320/v1/logs")
PENDING_TTL = float(os.environ.get("ARCHIVER_PENDING_TTL", 6 * 3600))
MAX_PENDING = int(os.environ.get("ARCHIVER_MAX_PENDING", 64))
CHAT_PATHS = ("/chat/completions", "/responses", "/messages")
KEPT_HEADERS = ("user-agent", "x-request-id", "x-session-id", "x-conversation-id",
                "x-claude-code-session-id", "x-vsr-session-id", "content-type")
EFFORT_KEYS = ("reasoning_effort",)

pending = {}
pending_lock = threading.Lock()
outbox = queue.Queue(maxsize=256)


def log(message):
    print(message, file=sys.stderr, flush=True)


def decode_body(part):
    """Decoded body text of a tap request/response object, or None."""
    raw = part.get("body")
    if not raw:
        return None
    data = base64.b64decode(raw)
    encoding = ",".join(header_values(part, "content-encoding")).lower()
    if "gzip" in encoding:
        try:
            data = gzip.decompress(data)
        except (OSError, EOFError):
            return None
    return data.decode("utf-8", "replace")


def header_values(part, name):
    for key, values in (part.get("headers") or {}).items():
        if key.lower() == name:
            return values
    return []


def header(part, name):
    values = header_values(part, name)
    return values[0] if values else None


def text_of(content):
    """Text of an OpenAI message content (string or list of parts)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        texts = [p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") in ("text", "input_text", "output_text")]
        return "\n".join(t for t in texts if t)
    return None


def to_parts(message):
    """OpenAI chat message -> GenAI semantic-convention parts."""
    parts = []
    if message.get("reasoning_content"):
        parts.append({"type": "reasoning", "content": message["reasoning_content"]})
    content = message.get("content")
    if isinstance(content, list):
        for item in content:
            if not isinstance(item, dict):
                continue
            if item.get("type") in ("text", "input_text", "output_text"):
                parts.append({"type": "text", "content": item.get("text", "")})
            else:
                parts.append({"type": item.get("type", "unknown")})
    elif content:
        if message.get("role") == "tool":
            parts.append({"type": "tool_call_response", "id": message.get("tool_call_id"), "response": content})
        else:
            parts.append({"type": "text", "content": content})
    for call in message.get("tool_calls") or []:
        function = call.get("function") or {}
        parts.append({"type": "tool_call", "id": call.get("id"), "name": function.get("name"),
                      "arguments": function.get("arguments")})
    return parts


def input_messages(body):
    messages = []
    for message in body.get("messages") or []:
        if isinstance(message, dict):
            messages.append({"role": message.get("role"), "parts": to_parts(message)})
    return messages


def parse_sse(text):
    """Rebuild a streamed chat completion from its SSE chunks."""
    result = {"choices": {}}
    for line in text.splitlines():
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload or payload == "[DONE]":
            continue
        try:
            chunk = json.loads(payload)
        except ValueError:
            continue
        for key in ("id", "model", "usage", "timings"):
            if chunk.get(key):
                result[key] = chunk[key]
        for choice in chunk.get("choices") or []:
            state = result["choices"].setdefault(choice.get("index", 0), {
                "content": [], "reasoning_content": [], "tool_calls": {}, "finish_reason": None})
            delta = choice.get("delta") or {}
            if delta.get("content"):
                state["content"].append(delta["content"])
            if delta.get("reasoning_content"):
                state["reasoning_content"].append(delta["reasoning_content"])
            for call in delta.get("tool_calls") or []:
                slot = state["tool_calls"].setdefault(call.get("index", 0), {"id": None, "name": "", "arguments": []})
                function = call.get("function") or {}
                slot["id"] = call.get("id") or slot["id"]
                slot["name"] += function.get("name") or ""
                slot["arguments"].append(function.get("arguments") or "")
            if choice.get("finish_reason"):
                state["finish_reason"] = choice["finish_reason"]
    choices = []
    for index in sorted(result["choices"]):
        state = result["choices"][index]
        message = {"role": "assistant", "content": "".join(state["content"]),
                   "reasoning_content": "".join(state["reasoning_content"]),
                   "tool_calls": [{"id": c["id"], "function": {"name": c["name"], "arguments": "".join(c["arguments"])}}
                                  for _, c in sorted(state["tool_calls"].items())]}
        choices.append({"index": index, "message": message, "finish_reason": state["finish_reason"]})
    result["choices"] = choices
    return result


def attr(key, value):
    if value is None:
        return None
    if isinstance(value, bool):
        return {"key": key, "value": {"boolValue": value}}
    if isinstance(value, int):
        return {"key": key, "value": {"intValue": str(value)}}
    if isinstance(value, float):
        return {"key": key, "value": {"doubleValue": value}}
    if isinstance(value, (list, dict)):
        value = json.dumps(value, ensure_ascii=False)
    return {"key": key, "value": {"stringValue": str(value)}}


def iso_to_ns(value):
    try:
        seconds, _, fraction = value.rstrip("Z").partition(".")
        base = calendar.timegm(time.strptime(seconds, "%Y-%m-%dT%H:%M:%S"))
        return int(base) * 10**9 + int((fraction + "000000000")[:9])
    except (AttributeError, ValueError):
        return time.time_ns()


def build_record(request_record, response_record):
    request = request_record.get("request") or {}
    response = (response_record or {}).get("response") or {}
    attributes = {
        "event.name": "gen_ai.client.inference.operation.details",
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "llama.cpp",
        "http.request.method": request.get("method"),
        "url.path": request.get("url"),
        "client.address": (request.get("remoteAddr") or "").rsplit(":", 1)[0] or None,
        "tap.id": request_record.get("id"),
    }
    for name in KEPT_HEADERS:
        value = header(request, name)
        if value:
            attributes["http.request.header." + name] = value

    body_text = decode_body(request)
    attributes["vsr.request.body_truncated"] = bool(request.get("bodyTruncated"))
    body = None
    if body_text:
        try:
            body = json.loads(body_text)
        except ValueError:
            attributes["vsr.request.body"] = body_text
    if isinstance(body, dict):
        attributes["gen_ai.request.model"] = body.get("model")
        attributes["gen_ai.request.max_tokens"] = body.get("max_tokens") or body.get("max_completion_tokens")
        attributes["gen_ai.request.temperature"] = body.get("temperature")
        attributes["gen_ai.request.top_p"] = body.get("top_p")
        attributes["gen_ai.request.stream"] = body.get("stream")
        kwargs = body.get("chat_template_kwargs") or {}
        attributes["gen_ai.request.reasoning_effort"] = body.get("reasoning_effort") or kwargs.get("reasoning_effort")
        if body.get("tools"):
            attributes["gen_ai.tool.definitions"] = body["tools"]
        if "messages" in body and request.get("url", "").split("?")[0].endswith("/chat/completions"):
            attributes["gen_ai.input.messages"] = input_messages(body)
        else:
            attributes["vsr.request.body"] = body

    if response_record is None:
        attributes["vsr.response.missing"] = True
    else:
        status = response.get("status")
        attributes["http.response.status_code"] = status
        attributes["vsr.duration_ms"] = round((response.get("duration") or 0) / 1e6, 1)
        attributes["vsr.response.body_truncated"] = bool(response.get("bodyTruncated"))
        for name, key in (("x-vsr-selected-decision", "vsr.selected_decision"),
                          ("x-vsr-selected-model", "vsr.selected_model"),
                          ("x-vsr-selected-recipe", "vsr.selected_recipe"),
                          ("x-vsr-replay-id", "vsr.replay_id"),
                          ("x-vsr-response-path", "vsr.response_path"),
                          ("x-vsr-warnings", "vsr.warnings")):
            attributes[key] = header(response, name)
        text = decode_body(response) or ""
        content_type = (header(response, "content-type") or "").lower()
        result = None
        if "text/event-stream" in content_type:
            result = parse_sse(text)
        elif text:
            try:
                result = json.loads(text)
            except ValueError:
                pass
        if isinstance(result, dict) and isinstance(result.get("choices"), list):
            outputs, reasons = [], []
            for choice in result["choices"]:
                message = choice.get("message") or {}
                outputs.append({"role": message.get("role", "assistant"), "parts": to_parts(message),
                                "finish_reason": choice.get("finish_reason")})
                reasons.append(choice.get("finish_reason"))
            attributes["gen_ai.output.messages"] = outputs
            attributes["gen_ai.response.finish_reasons"] = reasons
            attributes["gen_ai.response.id"] = result.get("id")
            attributes["gen_ai.response.model"] = result.get("model")
            usage = result.get("usage") or {}
            attributes["gen_ai.usage.input_tokens"] = usage.get("prompt_tokens")
            attributes["gen_ai.usage.output_tokens"] = usage.get("completion_tokens")
            details = usage.get("prompt_tokens_details") or {}
            attributes["gen_ai.usage.cache_read.input_tokens"] = details.get("cached_tokens")
            if result.get("timings"):
                attributes["vsr.llama.timings"] = result["timings"]
        elif text:
            # Errors and non-chat answers are kept as received, up to 64 KiB.
            attributes["vsr.response.body"] = text[:65536]
        if isinstance(status, int) and status >= 400:
            attributes["error.type"] = str(status)

    record = {
        "timeUnixNano": str(iso_to_ns(request_record.get("time"))),
        "observedTimeUnixNano": str(time.time_ns()),
        "eventName": "gen_ai.client.inference.operation.details",
        "severityNumber": 9,
        "severityText": "INFO",
        "body": {"stringValue": f"{request.get('method')} {request.get('url')} {attributes.get('http.response.status_code')}"},
        "attributes": [a for a in (attr(k, v) for k, v in attributes.items()) if a],
    }
    trace_id = request_record.get("traceId")
    if trace_id and len(trace_id) == 32:
        record["traceId"] = trace_id
    return record


def is_chat(request):
    return request.get("method") == "POST" and request.get("url", "").split("?")[0].endswith(CHAT_PATHS)


def enqueue(request_record, response_record):
    try:
        outbox.put_nowait(build_record(request_record, response_record))
    except queue.Full:
        log(f"archive queue full; dropped exchange {request_record.get('id')}")
    except Exception as error:  # keep serving on a malformed record
        log(f"could not build record {request_record.get('id')}: {error!r}")


def sender():
    resource = {"attributes": [attr("service.name", "glm53-chat-archive"), attr("host.name", socket.gethostname())]}
    while True:
        records = [outbox.get()]
        while len(records) < 16:
            try:
                records.append(outbox.get_nowait())
            except queue.Empty:
                break
        payload = json.dumps({"resourceLogs": [{"resource": resource, "scopeLogs": [
            {"scope": {"name": "glm53.chat-archive"}, "logRecords": records}]}]}).encode()
        for attempt in range(5):
            try:
                request = urllib.request.Request(OTLP_URL, payload, {"Content-Type": "application/json"})
                urllib.request.urlopen(request, timeout=30).read()
                break
            except OSError as error:
                if attempt == 4:
                    log(f"dropped {len(records)} record(s): collector unreachable ({error})")
                time.sleep(2 * (attempt + 1))


def sweeper():
    while True:
        time.sleep(60)
        cutoff = time.monotonic() - PENDING_TTL
        with pending_lock:
            stale = [key for key, (seen, _) in pending.items() if seen < cutoff]
            records = [pending.pop(key)[1] for key in stale]
        for record in records:
            enqueue(record, None)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        try:
            record = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        except (ValueError, OSError):
            self.send_response(400)
            self.end_headers()
            return
        self.send_response(204)
        self.end_headers()
        kind, key = record.get("kind"), record.get("id")
        if kind == "request":
            if not is_chat(record.get("request") or {}):
                return
            with pending_lock:
                pending[key] = (time.monotonic(), record)
                overflow = []
                while len(pending) > MAX_PENDING:
                    overflow.append(pending.pop(next(iter(pending)))[1])
            for old in overflow:
                enqueue(old, None)
        elif kind == "response":
            with pending_lock:
                entry = pending.pop(key, None)
            if entry:
                enqueue(entry[1], record)

    def do_GET(self):
        self.send_response(200 if self.path == "/health" else 404)
        self.end_headers()


def main():
    host, port = LISTEN.rsplit(":", 1)
    threading.Thread(target=sender, daemon=True).start()
    threading.Thread(target=sweeper, daemon=True).start()
    server = ThreadingHTTPServer((host, int(port)), Handler)
    log(f"chat archive listening on {LISTEN}, sending to {OTLP_URL}")
    server.serve_forever()


if __name__ == "__main__":
    main()
