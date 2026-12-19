#!/usr/bin/env python3
"""Loss-preserving chat compatibility adapter in front of the semantic router.

GLM-5.3 has no image input, so chat images become text: an optional vision model
(VISION_URL, VISION_MODEL, key in VISION_KEY_FILE) describes each image once, and the
description replaces it in this and later requests of the conversation.

GLM's chat template opens the prompt with the reasoning effort, so a different effort
than in the previous request makes llama-server process the whole conversation again.
The normalizer therefore sends the highest effort of the conversation's earlier turns
as request metadata (glm_effort_floor), recomputed through the router's routing
preview; the router's decisions never go below it, so effort only rises within a
conversation and changes at most twice (low, high, max).
"""
import hashlib
import http.client
import json
import os
import re
import sys
import threading
import time
import uuid
from collections import OrderedDict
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
IMAGE_PART_TYPES = {"image_url", "input_image"}
IMAGE_DATA_URL = re.compile(r"data:image/(png|jpeg|jpg|webp);base64,[A-Za-z0-9+/=\s]+")
VISION_URL = os.environ.get("VISION_URL", "").rstrip("/")
VISION_MODEL = os.environ.get("VISION_MODEL", "")
VISION_KEY_FILE = os.environ.get("VISION_KEY_FILE", "/run/secrets/vision-api-key")
VISION_TIMEOUT = 120
VISION_MAX_TOKENS = 2048
# New descriptions per request; cached images do not count.
MAX_NEW_DESCRIPTIONS = 8
DESCRIPTION_CACHE_ENTRIES = 512
FAILURE_RETRY_SECONDS = 60
DESCRIBE_PROMPT = (
    "Describe this image for an assistant that cannot see it. Start with one sentence saying what "
    "it is. Then report its content in detail: transcribe the readable text (titles, file and folder "
    "names, code, messages, numbers and values) in reading order, and describe the layout and anything "
    "highlighted, selected or in an error state. For charts and diagrams, give the axes, labels and "
    "values. Skip purely decorative icons and never repeat yourself. If text is too small to read, say "
    "so instead of guessing."
)
# Qwen3.5's recommended non-thinking sampling; greedy decoding loops on dense screenshots.
DESCRIBE_SAMPLING = {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "presence_penalty": 1.5}
ROUTER_API = ("127.0.0.1", 8898)
# Request metadata the router's effort-floor-* signals read (router-config.yaml).
EFFORT_FLOOR_KEY = "glm_effort_floor"
EFFORT_RANK = {"low": 0, "high": 1, "max": 2}
EFFORT_CACHE_ENTRIES = 4096
EFFORT_LOOKUP_SECONDS = 15
EFFORT_TIMEOUT = 10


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


def collapse_repeats(text, keep=3):
    """Drop a looping description's repeats; only used when it hit the length limit."""
    lines = [line.strip() for line in text.splitlines() if line.strip() and line.strip() != "```"]
    if len(lines) < 20 or len(set(lines)) > len(lines) / 2:
        return text
    counts, kept, removed = {}, [], 0
    for line in text.splitlines():
        key = line.strip()
        if key and key != "```":
            counts[key] = counts.get(key, 0) + 1
            if counts[key] > keep:
                removed += 1
                continue
        kept.append(line)
    text = re.sub(r"(?:```\s*\n\s*```\s*\n?)+", "", "\n".join(kept))
    return re.sub(r"\n{3,}", "\n\n", text).strip() + f"\n[{removed} repeated lines removed.]"


class ImageDescriber:
    """Describes chat images with the vision model, once per image (keyed by SHA-256)."""

    def __init__(self):
        self.cache = OrderedDict()
        self.failures = {}
        self.inflight = {}
        self.lock = threading.Lock()

    @staticmethod
    def key():
        if not VISION_URL or not VISION_MODEL:
            return None
        try:
            with open(VISION_KEY_FILE, encoding="utf-8") as handle:
                return handle.read().strip() or None
        except OSError:
            return None

    def recent_failure(self, digest):
        failed = self.failures.get(digest)
        if failed and time.monotonic() - failed[0] < FAILURE_RETRY_SECONDS:
            return failed[1]
        return None

    def describe(self, url, digest, allow_new=True):
        """Return (description or None, source, reason)."""
        with self.lock:
            if digest in self.cache:
                self.cache.move_to_end(digest)
                return self.cache[digest], "cached", None
            failed = self.recent_failure(digest)
            if failed:
                return None, "unavailable", failed
            if not allow_new:
                return None, "unavailable", f"more than {MAX_NEW_DESCRIPTIONS} new images in one request"
            gate = self.inflight.setdefault(digest, threading.Lock())
        with gate:
            with self.lock:
                if digest in self.cache:
                    return self.cache[digest], "cached", None
                failed = self.recent_failure(digest)
                if failed:
                    return None, "unavailable", failed
            try:
                text = self.request(url)
            except (OSError, http.client.HTTPException, ValueError) as error:
                reason = str(error)[:200] or type(error).__name__
                with self.lock:
                    self.failures[digest] = (time.monotonic(), reason)
                    self.inflight.pop(digest, None)
                return None, "unavailable", reason
            with self.lock:
                self.cache[digest] = text
                self.failures.pop(digest, None)
                self.inflight.pop(digest, None)
                while len(self.cache) > DESCRIPTION_CACHE_ENTRIES:
                    self.cache.popitem(last=False)
            return text, "described", None

    def request(self, url):
        key = self.key()
        if key is None:
            raise ValueError("no vision model is configured")
        target = urlsplit(VISION_URL)
        connection = http.client.HTTPConnection(target.hostname, target.port or 80, timeout=VISION_TIMEOUT)
        try:
            body = json.dumps({
                "model": VISION_MODEL, "stream": False, **DESCRIBE_SAMPLING,
                "max_tokens": VISION_MAX_TOKENS,
                "chat_template_kwargs": {"enable_thinking": False},
                "messages": [
                    {"role": "system", "content": DESCRIBE_PROMPT},
                    {"role": "user", "content": [
                        {"type": "image_url", "image_url": {"url": url}},
                        {"type": "text", "text": "Describe this image."}]},
                ],
            }).encode()
            connection.request("POST", target.path + "/chat/completions", body=body, headers={
                "Content-Type": "application/json", "Authorization": f"Bearer {key}"})
            response = connection.getresponse()
            data = response.read(MAX_BODY + 1)
            if response.status != 200:
                raise ValueError(f"vision model returned HTTP {response.status}")
            choice = json.loads(data)["choices"][0]
            text = (choice.get("message") or {}).get("content")
            if not isinstance(text, str) or not text.strip():
                raise ValueError("vision model returned no description")
            if choice.get("finish_reason") == "length":
                text = collapse_repeats(text) + "\n[Description cut at the length limit.]"
            return text.strip()
        except (KeyError, IndexError, TypeError) as error:
            raise ValueError("malformed vision model response") from error
        finally:
            connection.close()


DESCRIBER = ImageDescriber()


def call_json(address, method, path, body=None):
    connection = http.client.HTTPConnection(*address, timeout=EFFORT_TIMEOUT)
    try:
        data = None if body is None else json.dumps(body).encode()
        headers = {} if body is None else {"Content-Type": "application/json"}
        connection.request(method, path, body=data, headers=headers)
        response = connection.getresponse()
        payload = response.read(MAX_BODY + 1)
        if response.status != 200:
            raise ValueError(f"{path} returned HTTP {response.status}")
        return json.loads(payload)
    finally:
        connection.close()


class EffortFloor:
    """The highest reasoning effort of a conversation's earlier turns.

    GLM's chat template opens the prompt with the effort, so a lower effort than in an
    earlier turn would make llama-server process the whole conversation again. The
    router decides from the user messages up to a turn, so its routing preview recomputes
    earlier decisions without stored state; results are cached per turn.
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.efforts = OrderedDict()
        self.config_hash = None
        self.decisions = {}
        self.config_failed = None

    def effort_for(self, decision):
        """The effort a routing decision runs with, or None if unknown."""
        with self.lock:
            loaded = bool(self.decisions)
            failed = self.config_failed
        if not loaded:
            if failed is not None and time.monotonic() - failed < FAILURE_RETRY_SECONDS:
                return None
            try:
                self.load_decisions(self.config_hash)
            except (OSError, http.client.HTTPException, ValueError, AttributeError, TypeError):
                with self.lock:
                    self.config_failed = time.monotonic()
                return None
        with self.lock:
            return next((effort for (_, name), effort in self.decisions.items() if name == decision), None)

    def load_decisions(self, config_hash):
        config = call_json(ROUTER_API, "GET", "/api/v1/config")
        decisions = {}
        for recipe in config.get("recipes") or []:
            for decision in recipe.get("decisions") or []:
                references = decision.get("modelRefs") or [{}]
                effort = references[0].get("reasoning_effort")
                if isinstance(effort, str) and references[0].get("use_reasoning", True):
                    # GLM's template treats every other value as max.
                    decisions[(recipe.get("name"), decision.get("name"))] = (
                        effort if effort in ("low", "high") else "max")
        with self.lock:
            self.decisions, self.config_hash = decisions, config_hash

    def lookup(self, user_messages):
        # Without metadata, the preview returns the turn's own decision, not a floored one.
        preview = call_json(ROUTER_API, "POST", "/api/v1/routing/preview",
                            {"model": "vllm-sr/auto", "messages": user_messages})
        with self.lock:
            stale = preview.get("config_hash") != self.config_hash
        if stale:
            self.load_decisions(preview.get("config_hash"))
        with self.lock:
            return self.decisions.get((preview.get("recipe"), preview.get("routing_decision")))

    def floor(self, messages):
        """Return (floor effort or None, earlier turns, routing previews made)."""
        # A turn ends with its last user message before an assistant message; the
        # request's own last user message is the current turn, which the router decides.
        users, ends, last_user = [], [], None
        for index, message in enumerate(messages):
            role = message.get("role") if isinstance(message, dict) else None
            if role == "user":
                users.append(index)
                last_user = index
            elif role == "assistant" and last_user is not None and last_user not in ends:
                ends.append(last_user)
        if users and ends and ends[-1] == users[-1]:
            ends.pop()
        best, previews = None, 0
        if not ends:
            return best, 0, previews
        digest = hashlib.sha256()
        routed = []
        deadline = time.monotonic() + EFFORT_LOOKUP_SECONDS
        turn_ends = set(ends)
        for index in users:
            if index > ends[-1] or best == "max":
                break
            content = messages[index].get("content")
            routed.append({"role": "user", "content": content})
            digest.update(json.dumps(content, ensure_ascii=False, sort_keys=True)
                          .encode("utf-8", "surrogatepass") + b"\0")
            if index not in turn_ends:
                continue
            key = digest.hexdigest()
            with self.lock:
                effort = self.efforts.get(key)
                if effort is not None:
                    self.efforts.move_to_end(key)
            if effort is None:
                if time.monotonic() > deadline:
                    break
                try:
                    effort = self.lookup(list(routed))
                except (OSError, http.client.HTTPException, ValueError, AttributeError, TypeError):
                    break
                previews += 1
                if effort is None:
                    break
                with self.lock:
                    self.efforts[key] = effort
                    while len(self.efforts) > EFFORT_CACHE_ENTRIES:
                        self.efforts.popitem(last=False)
            if best is None or EFFORT_RANK[effort] > EFFORT_RANK[best]:
                best = effort
        return best, len(ends), previews


EFFORTS = EffortFloor()


class CompatibilityAdapter:
    def __init__(self, payload):
        self.payload = payload
        self.fields = []
        self.retries = 0
        self.metadata_keys = []
        self.images = 0
        self.floor_changed = False

    def apply_effort_floor(self, floors):
        """Set the effort floor metadata; returns (floor, earlier turns, previews)."""
        if not isinstance(self.payload, dict) or not isinstance(self.payload.get("messages"), list):
            return None, 0, 0
        metadata = self.payload.get("metadata")
        if metadata is not None and not isinstance(metadata, dict):
            return None, 0, 0
        floor, turns, previews = floors.floor(self.payload["messages"])
        metadata = dict(metadata or {})
        # Only the gateway sets the floor; a client value is replaced.
        changed = metadata.pop(EFFORT_FLOOR_KEY, None) is not None
        if floor in ("high", "max"):
            metadata[EFFORT_FLOOR_KEY] = floor
            changed = True
        if changed:
            if metadata or "metadata" in self.payload:
                self.payload["metadata"] = metadata
            self.floor_changed = True
        return floor, turns, previews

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

    def describe_images(self, describer, log=None):
        """Replace every image part with a text description; GLM has no image input."""
        if not isinstance(self.payload, dict) or not isinstance(self.payload.get("messages"), list):
            return
        new = 0
        for index, message in enumerate(self.payload["messages"]):
            content = message.get("content") if isinstance(message, dict) else None
            if not isinstance(content, list):
                continue
            for position, part in enumerate(content):
                if not isinstance(part, dict) or part.get("type") not in IMAGE_PART_TYPES:
                    continue
                self.images += 1
                number = self.images
                image = part.get("image_url")
                url = image.get("url") if isinstance(image, dict) else image
                url = url if isinstance(url, str) else ""
                digest = hashlib.sha256(url.encode("utf-8", "surrogatepass")).hexdigest()
                started = time.monotonic()
                if IMAGE_DATA_URL.fullmatch(url):
                    text, source, reason = describer.describe(url, digest, new < MAX_NEW_DESCRIPTIONS)
                    new += source != "cached"
                else:
                    text, source = None, "unavailable"
                    reason = ("remote image URLs are not fetched" if url.startswith(("http://", "https://"))
                              else "only PNG, JPEG and WebP data URLs are supported")
                if text is not None:
                    replacement = (f"[Image {number}: this model cannot see images, so the vision model "
                                   f"{VISION_MODEL} described it.]\n{text}\n[End of image {number}.]")
                else:
                    replacement = (f"[Image {number}: this message contained an image that this model cannot "
                                   f"see, and it could not be described ({reason}). If the request depends on "
                                   f"it, say so.]")
                content[position] = {"type": "text", "text": replacement}
                value = {"type": part["type"], "sha256": digest, "bytes": len(url)}
                if isinstance(image, dict) and isinstance(image.get("detail"), str):
                    value["detail"] = image["detail"][:32]
                self.fields.append({"path": ["messages", index, "content", position], "value": value,
                                    "handling": "image_description" if text is not None else "image_unavailable"})
                if log is not None:
                    log(number=number, sha256=digest[:16], bytes=len(url), source=source,
                        duration_ms=round((time.monotonic() - started) * 1000), reason=reason)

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
        if not self.fields and not self.floor_changed:
            return original
        try:
            if self.fields:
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
        notice = f"adapted; preserved={len(self.fields)}; context={context}; retries={self.retries}"
        return notice + f"; images={self.images}" if self.images else notice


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
        self.adapter.describe_images(DESCRIBER, self.log_image)
        started = time.monotonic()
        floor, turns, previews = self.adapter.apply_effort_floor(EFFORTS)
        if turns:
            record = {"request_id": self.request_id, "floor": floor, "earlier_turns": turns,
                      "previews": previews, "duration_ms": round((time.monotonic() - started) * 1000)}
            print(f"normalizer: effort-floor {json.dumps(record)}", file=sys.stderr, flush=True)
        messages = payload.get("messages") if isinstance(payload, dict) else None
        if isinstance(messages, list):
            last = next((message for message in reversed(messages) if isinstance(message, dict)
                         and message.get("role") not in ("system", "developer")), None)
            # Agent tool steps continue their user turn and keep its decision.
            kind = ("step" if not last or last.get("role") != "user" else "turn" if turns else "start")
            self.effort_info = {"kind": kind, "floor": floor, "earlier_turns": turns}
        return self.adapter.encode(body)

    def log_effort(self, decision):
        """One record per routed chat request for the effort panels in Grafana."""
        info = self.effort_info
        effort = EFFORTS.effort_for(decision) if decision else None
        if info["kind"] in ("start", "step"):
            change = info["kind"]
        elif effort is None or info["floor"] is None:
            change = "unknown"
        else:
            change = "promotion" if EFFORT_RANK[effort] > EFFORT_RANK[info["floor"]] else "same"
        record = {"request_id": self.request_id, "kind": info["kind"], "floor": info["floor"],
                  "decision": decision, "effort": effort, "change": change}
        if change == "promotion":
            record["from"] = info["floor"]
        print(f"normalizer: effort {json.dumps(record)}", file=sys.stderr, flush=True)

    def log_image(self, **details):
        # Size and hash only: never image data or descriptions.
        print(f"normalizer: image {json.dumps({'request_id': self.request_id, **details})}",
              file=sys.stderr, flush=True)

    def proxy(self):
        self.close_connection = True
        self.adapter = None
        self.effort_info = None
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
            if self.effort_info is not None and response.status == 200:
                self.log_effort(response.getheader("x-vsr-selected-decision"))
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
