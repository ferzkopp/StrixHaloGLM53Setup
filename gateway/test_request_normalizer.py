"""HTTP regression tests for the Copilot compatibility proxy (standard library)."""
import copy
import http.client
import importlib.util
import io
import json
import queue
import socket
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

spec = importlib.util.spec_from_file_location(
    "normalizer", Path(__file__).with_name("request-normalizer.py"))
normalizer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(normalizer)

ERROR_BODY = b'{"error":{"type":"unknown_parameter","message":"Unknown message field"}}'
FIRST_EVENT = b'data: {"choices":[{"delta":{"content":"first"}}]}\n\n'
LAST_EVENT = b"data: [DONE]\n\n"


class StrictRouter(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def reply(self, status, body):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("x-vsr-selected-decision", self.headers.get("x-test-decision", "default-low-effort"))
        self.send_header("Connection", "close, x-upstream-hop")
        self.send_header("x-upstream-hop", "remove-me")
        self.end_headers()
        if self.command != "HEAD" and status not in (204, 304):
            self.wfile.write(body)

    def handle_request(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.server.requests.put((self.command, self.path, self.headers, body))
        if self.headers.get("Authorization") != "Bearer test-key":
            self.reply(401, b'{"error":"unauthorized"}')
            return
        path = urlsplit(self.path)
        if self.command == "POST" and path.path == "/v1/chat/completions":
            payload = json.loads(body)
            error = parse_qs(path.query).get("error", [None])[0]
            if error:
                errors = {
                    "missing-param": ERROR_BODY,
                    "missing-field": self.unknown_body("messages[].absent"),
                    "protected": self.unknown_body("messages[].content"),
                    "tool-schema": self.unknown_body("tools[].function.parameters.properties.extra"),
                    "invalid": b'{"error":{"code":"invalid_request","param":"messages[].content"}}',
                    "non-json": b"not JSON",
                    "large": b"x" * (normalizer.MAX_ERROR_BODY + 11),
                    "server": self.unknown_body("messages[].client_note"),
                }
                self.reply(500 if error == "server" else 400, errors[error])
                return
            metadata = payload.get("metadata", {})
            metadata_error = None
            if len(metadata) > 256:
                metadata_error = "metadata_entries_limit"
            elif any(len(key.encode("utf-8")) > 256 or len(value.encode("utf-8")) > 8192
                     for key, value in metadata.items()):
                metadata_error = "metadata_field_limit"
            elif sum(len(key.encode("utf-8")) + len(value.encode("utf-8"))
                     for key, value in metadata.items()) > 65536:
                metadata_error = "metadata_limit"
            if metadata_error:
                self.reply(400, json.dumps({"error": {"type": "invalid_request_error",
                                                     "code": metadata_error}}).encode())
                return
            for field in payload:
                if field.startswith("client_"):
                    self.reply(400, self.unknown_body(field))
                    return
            allowed = {"role", "content", "reasoning_content", "reasoning_details",
                       "tool_calls", "tool_call_id", "name"}
            for index, message in enumerate(payload.get("messages", [])):
                if not isinstance(message, dict):
                    continue
                for field in message:
                    if field not in allowed:
                        prefix = f"messages[{index}]" if "indexed" in parse_qs(path.query) else "messages[]"
                        self.reply(400, self.unknown_body(f"{prefix}.{field}"))
                        return
                content = message.get("content")
                if isinstance(content, list):
                    for part in content:
                        if isinstance(part, dict) and "client_note" in part:
                            self.reply(400, self.unknown_body("messages[].content[].client_note"))
                            return
                for call in message.get("tool_calls", []):
                    for field in call:
                        if field.startswith("client_"):
                            self.reply(400, self.unknown_body(f"messages[].tool_calls[].{field}"))
                            return
                    for field in call.get("function", {}):
                        if field.startswith("client_"):
                            self.reply(400, self.unknown_body(f"messages[].tool_calls[].function.{field}"))
                            return
            for tool in payload.get("tools", []):
                for field in tool:
                    if field.startswith("client_"):
                        self.reply(400, self.unknown_body(f"tools[].{field}"))
                        return
                for field in tool.get("function", {}):
                    if field.startswith("client_"):
                        self.reply(400, self.unknown_body(f"tools[].function.{field}"))
                        return
        if path.path == "/failure":
            self.reply(429, b'{"error":"rate limited"}')
        elif path.path in ("/empty", "/cached"):
            self.reply(204 if path.path == "/empty" else 304, b"")
        elif path.path == "/truncated":
            self.send_response(200)
            self.send_header("Content-Length", "100")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(b"short")
        elif parse_qs(path.query).get("stream") == ["true"]:
            framing = parse_qs(path.query)["framing"][0]
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("x-vsr-selected-decision", "default-low-effort")
            if framing == "chunked":
                self.send_header("Transfer-Encoding", "chunked")
            elif framing == "length":
                self.send_header("Content-Length", str(len(FIRST_EVENT + LAST_EVENT)))
            self.send_header("Connection", "close")
            self.end_headers()

            def emit(event):
                if framing == "chunked":
                    event = f"{len(event):x}\r\n".encode() + event + b"\r\n"
                self.wfile.write(event)
                self.wfile.flush()

            emit(FIRST_EVENT)
            if not self.server.release_stream.wait(5):
                return
            emit(LAST_EVENT)
            if framing == "chunked":
                self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
            self.server.stream_finished.set()
        else:
            self.reply(200, b'{"ok":true}')
        self.close_connection = True

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = handle_request

    @staticmethod
    def unknown_body(path):
        return json.dumps({"error": {"type": "invalid_request_error",
                                     "code": "unknown_parameter", "param": path}}).encode()



class FakeVision(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        self.server.calls.append((self.path, self.headers.get("Authorization"), body))
        status, reply = self.server.reply
        data = json.dumps(reply).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


ROUTER_CONFIG = {"recipes": [{"name": "glm", "decisions": [
    {"name": "hard-max-effort", "modelRefs": [{"model": "glm53-strix", "use_reasoning": True,
                                                "reasoning_effort": "max"}]},
    {"name": "medium-high-effort", "modelRefs": [{"model": "glm53-strix", "use_reasoning": True,
                                                   "reasoning_effort": "high"}]},
    {"name": "default-low-effort", "modelRefs": [{"model": "glm53-strix", "use_reasoning": True,
                                                   "reasoning_effort": "low"}]},
]}]}


class FakeEffortServices(BaseHTTPRequestHandler):
    """The router's management API: configuration and routing preview."""
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def send_json(self, status, value):
        data = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.server.calls.append(("GET", self.path, None))
        if self.path == "/api/v1/config":
            self.send_json(200, ROUTER_CONFIG)
        else:
            self.send_json(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        self.server.calls.append(("POST", self.path, body))
        if self.server.preview_status != 200:
            self.send_json(self.server.preview_status, {"error": "unavailable"})
            return
        # Like the router: skip reminder-only user messages, decide on the last real one.
        texts = [message["content"] for message in body["messages"]
                 if not str(message["content"]).startswith("<system_reminder>")]
        last = str(texts[-1]).lower()
        decision = ("hard-max-effort" if "prove" in last else
                    "medium-high-effort" if "plan" in last else "default-low-effort")
        self.send_json(200, {"config_hash": "hash-1", "recipe": "glm", "routing_decision": decision})


class NormalizerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.router = ThreadingHTTPServer(("127.0.0.1", 0), StrictRouter)
        cls.router.requests = queue.Queue()
        cls.router.release_stream = threading.Event()
        cls.router.stream_finished = threading.Event()
        cls.upstream_patch = patch.object(normalizer, "UPSTREAM", cls.router.server_address)
        cls.upstream_patch.start()
        # No router management API: no effort floor unless a test provides one.
        unused = socket.socket()
        unused.bind(("127.0.0.1", 0))
        cls.efforts_patches = [patch.object(normalizer, "ROUTER_API", unused.getsockname()),
                               patch.object(normalizer, "EFFORTS", normalizer.EffortFloor())]
        unused.close()
        for patcher in cls.efforts_patches:
            patcher.start()
        cls.proxy = ThreadingHTTPServer(("127.0.0.1", 0), normalizer.Handler)
        cls.threads = []
        for server in (cls.router, cls.proxy):
            thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
            thread.start()
            cls.threads.append(thread)

    @classmethod
    def tearDownClass(cls):
        cls.router.release_stream.set()
        for server in (cls.proxy, cls.router):
            server.shutdown()
            server.server_close()
        for thread in cls.threads:
            thread.join()
        cls.upstream_patch.stop()
        for patcher in cls.efforts_patches:
            patcher.stop()

    def setUp(self):
        while not self.router.requests.empty():
            self.router.requests.get_nowait()

    def connection(self):
        connection = http.client.HTTPConnection(*self.proxy.server_address, timeout=3)
        self.addCleanup(connection.close)
        return connection

    def request(self, method="POST", path="/v1/chat/completions", body=None, headers=None, **kwargs):
        connection = self.connection()
        connection.request(method, path, body=body, headers=headers if headers is not None else {
            "Authorization": "Bearer test-key", "Content-Type": "application/json",
        }, **kwargs)
        response = connection.getresponse()
        return response.status, response.headers, response.read()

    def raw_request(self, headers, body=b""):
        with socket.create_connection(self.proxy.server_address, timeout=3) as client:
            client.sendall(b"POST /v1/chat/completions HTTP/1.1\r\nHost: localhost\r\n"
                           + headers + b"\r\n" + body)
            client.shutdown(socket.SHUT_WR)
            response = http.client.HTTPResponse(client)
            response.begin()
            return response.status, response.read()

    def test_preserves_direct_message_metadata_and_leaves_nested_data_until_rejected(self):
        payload = {
            "model": "glm-5.3-flash", "cot_id": "top-level-kept",
            "cot_summary": "top-level-summary-kept",
            "messages": [
                {"role": "assistant", "cot_id": "opaque", "content": None,
                 "cot_summary": "Preserve replayed summary.",
                 "reasoning_content": "Preserve reasoning.",
                 "tool_calls": [{"id": "call-1", "type": "function", "cot_id": "nested-kept",
                                 "cot_summary": "nested-summary-kept",
                                 "function": {"name": "lookup",
                                              "arguments": '{"cot_id":"kept","cot_summary":"kept"}'}}]},
                {"role": "tool", "cot_id": None, "tool_call_id": "call-1",
                 "cot_summary": None,
                 "content": '{"cot_id":"tool-result-kept","cot_summary":"tool-summary-kept"}'},
                {"role": "user", "content": [{"type": "text", "text": "Continue.",
                                             "cot_id": "content-part-kept",
                                             "cot_summary": "content-summary-kept"}]},
            ],
            "temperature": 0.25, "max_tokens": 128, "stream": False,
            "chat_template_kwargs": {"cot_id": "extension-kept",
                                    "cot_summary": "extension-summary-kept", "clear_thinking": False},
        }
        expected = copy.deepcopy(payload)
        for message in expected["messages"]:
            message.pop("cot_id", None)
            message.pop("cot_summary", None)
        expected["messages"][0]["reasoning_content"] += "\n\nPreserve replayed summary."
        status, _, _ = self.request(body=json.dumps(payload).encode())
        self.assertEqual(status, 200)
        _, _, headers, body = self.router.requests.get(timeout=1)
        forwarded = json.loads(body)
        preserved = json.loads(forwarded.pop("metadata")["compatibility_adapter"])["fields"]
        self.assertEqual(forwarded, expected)
        self.assertEqual([(item["path"], item["value"]) for item in preserved], [
            (["messages", 0, "cot_summary"], "Preserve replayed summary."),
            (["messages", 0, "cot_id"], "opaque"),
            (["messages", 1, "cot_summary"], None),
            (["messages", 1, "cot_id"], None),
        ])
        self.assertEqual(int(headers["Content-Length"]), len(body))

    def test_cot_summary_preserves_reasoning_without_overwriting_or_duplicating(self):
        for summary in ("Replayed reasoning summary.", "Preserve reasoning.", "", None):
            with self.subTest(summary=summary):
                message = {"role": "assistant", "content": "Ready.",
                           "reasoning_content": "Preserve reasoning.", "cot_summary": summary}
                status, _, _ = self.request(body=json.dumps({"messages": [message]}).encode())
                self.assertEqual(status, 200)
                del message["cot_summary"]
                if summary and summary != message["reasoning_content"]:
                    message["reasoning_content"] += "\n\n" + summary
                forwarded = json.loads(self.router.requests.get(timeout=1)[3])
                preserved = json.loads(forwarded.pop("metadata")["compatibility_adapter"])["fields"]
                self.assertEqual(forwarded, {"messages": [message]})
                self.assertEqual(preserved[0]["value"], summary)

    def test_metadata_value_boundaries_preserve_exact_json(self):
        field = {"path": ["messages", 0, "cot_summary"], "value": "", "handling": "reasoning_content"}
        empty = json.dumps({"fields": [field]}, ensure_ascii=False)
        prefix_bytes = empty.index('"value": "') + len('"value": "')
        summaries = ["x" * (size - len(empty)) for size in (8191, 8192, 8193)]
        summaries.append("x" * (8191 - prefix_bytes) + "\u20ac\U0001f600" + "tail")
        for summary in summaries:
            with self.subTest(summary_bytes=len(summary.encode("utf-8"))):
                field["value"] = summary
                expected = json.dumps({"fields": [field]}, ensure_ascii=False)
                status, _, _ = self.request(body=json.dumps({
                    "messages": [{"role": "assistant", "content": "Ready.", "cot_summary": summary}],
                }).encode())
                self.assertEqual(status, 200)
                forwarded = json.loads(self.router.requests.get(timeout=1)[3])
                self.assertEqual(forwarded["messages"][0]["reasoning_content"], summary)
                metadata = forwarded["metadata"]
                root = metadata["compatibility_adapter"]
                if len(expected.encode("utf-8")) <= 8192:
                    self.assertEqual(metadata, {"compatibility_adapter": expected})
                else:
                    keys = json.loads(root)["chunks"]
                    self.assertEqual(set(metadata), {"compatibility_adapter", *keys})
                    self.assertEqual("".join(metadata[key] for key in keys), expected)
                    self.assertTrue(all(len(value.encode("utf-8")) <= 8192 for value in metadata.values()))
                    if "\u20ac" in summary:
                        self.assertEqual(len(metadata[keys[0]].encode("utf-8")), 8191)
                self.assertTrue(self.router.requests.empty())

    def test_chunked_metadata_is_rebuilt_on_retry_without_overwriting_caller_keys(self):
        caller = {"compatibility_adapter": "caller-owned", "compatibility_adapter_3": "also-owned",
                  "other": "keep"}
        summary, note = "s" * 9000, "n" * 9000
        payload = {"metadata": caller, "messages": [
            {"role": "assistant", "content": "Ready.", "cot_summary": summary, "client_note": note},
        ]}
        status, headers, _ = self.request(body=json.dumps(payload).encode())
        self.assertEqual(status, 200)
        self.assertIn("retries=1", headers["X-GLM-Compatibility"])
        for count in (1, 2):
            forwarded = json.loads(self.router.requests.get(timeout=1)[3])
            metadata = forwarded["metadata"]
            self.assertEqual({key: metadata[key] for key in caller}, caller)
            keys = json.loads(metadata["compatibility_adapter_2"])["chunks"]
            self.assertEqual(set(metadata), {*caller, "compatibility_adapter_2", *keys})
            fields = json.loads("".join(metadata[key] for key in keys))["fields"]
            self.assertEqual(len(fields), count)
            self.assertEqual(fields[0], {"path": ["messages", 0, "cot_summary"],
                                         "value": summary, "handling": "reasoning_content"})
            if count == 2:
                self.assertEqual(fields[1], {"path": ["messages", 0, "client_note"],
                                             "value": note, "handling": "message_context"})
                self.assertIn(note, forwarded["messages"][0]["content"])
            self.assertEqual(forwarded["messages"][0]["reasoning_content"], summary)
        self.assertTrue(self.router.requests.empty())

    def test_metadata_capacity_limits_return_explicit_errors_without_forwarding(self):
        opaque = "o" * 9000
        preserved = json.dumps({"fields": [
            {"path": ["messages", 0, "cot_id"], "value": opaque, "handling": "metadata_only"},
        ]})
        owned = {
            "compatibility_adapter": json.dumps({"chunks": ["compatibility_adapter_2", "compatibility_adapter_3"]}),
            "compatibility_adapter_2": preserved[:8192],
            "compatibility_adapter_3": preserved[8192:],
        }
        padding = {f"pad{i}": "x" * 8192 for i in range(6)}
        used = sum(len(key) + len(value) for key, value in padding.items())
        remaining = 65536 - used - len("tail") - sum(len(key) + len(value) for key, value in owned.items())
        for label, metadata, expected in [
            ("exact aggregate", {**padding, "tail": "x" * remaining}, 200),
            ("excess aggregate", {**padding, "tail": "x" * (remaining + 1)}, 413),
            ("exact entries", {f"key{i}": "" for i in range(253)}, 200),
            ("excess entries", {f"key{i}": "" for i in range(254)}, 413),
        ]:
            with self.subTest(case=label):
                status, _, body = self.request(body=json.dumps({
                    "metadata": metadata, "messages": [{"role": "assistant", "cot_id": opaque}],
                }).encode())
                self.assertEqual(status, expected)
                if expected == 200:
                    forwarded = json.loads(self.router.requests.get(timeout=1)[3])["metadata"]
                    self.assertEqual({key: forwarded[key] for key in metadata}, metadata)
                    self.assertEqual(forwarded, {**metadata, **owned})
                else:
                    error = json.loads(body)["error"]
                    self.assertEqual(error["type"], "normalizer_error")
                    self.assertIn("metadata", error["message"])
                    self.assertIn("not discarded", error["message"])
                self.assertTrue(self.router.requests.empty())
        status, _, body = self.request(body=json.dumps({
            "messages": [{"role": "assistant", "cot_summary": "x" * 65536}],
        }).encode())
        self.assertEqual(status, 413)
        self.assertIn("not discarded", json.loads(body)["error"]["message"])
        self.assertTrue(self.router.requests.empty())

    def test_caller_metadata_byte_limits_are_checked_without_rewriting(self):
        for metadata, expected in [
            ({"\u00e9" * 128: "keep"}, 200),
            ({"\u00e9" * 129: "keep"}, 400),
            ({"caller": "\u20ac" * 2730 + "xx"}, 200),
            ({"caller": "\u20ac" * 2730 + "xxx"}, 400),
        ]:
            with self.subTest(expected=expected, key=next(iter(metadata))[:10]):
                status, _, body = self.request(body=json.dumps({
                    "metadata": metadata, "messages": [{"role": "assistant", "cot_id": "opaque"}],
                }).encode())
                self.assertEqual(status, expected)
                if expected == 200:
                    forwarded = json.loads(self.router.requests.get(timeout=1)[3])["metadata"]
                    self.assertEqual({key: forwarded[key] for key in metadata}, metadata)
                else:
                    self.assertEqual(json.loads(body)["error"]["type"], "normalizer_error")
                self.assertTrue(self.router.requests.empty())

    def test_metadata_errors_without_adaptation_pass_through_unchanged(self):
        body = json.dumps({"metadata": {"caller": "x" * 8193},
                           "messages": [{"role": "user", "content": "Hello."}]}).encode()
        status, headers, result = self.request(body=body)
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(result)["error"]["code"], "metadata_field_limit")
        self.assertIsNone(headers.get("X-GLM-Compatibility"))
        self.assertEqual(self.router.requests.get(timeout=1)[3], body)
        self.assertTrue(self.router.requests.empty())

    def test_post_normalization_logs_are_correlated_size_only_per_attempt(self):
        caller_key = "private-caller-key"
        caller_value = "private-caller-value"
        summary, note = "private-reasoning-" * 600, "private-client-note"
        payload = {"metadata": {caller_key: caller_value}, "messages": [
            {"role": "assistant", "content": "private-prompt", "cot_summary": summary,
             "cot_id": "private-opaque-token", "client_note": note},
        ]}
        for path, expected_status, attempts in [
            ("/v1/chat/completions", 200, 2),
            ("/v1/chat/completions?error=invalid", 400, 1),
        ]:
            with self.subTest(path=path):
                with patch.object(normalizer.sys, "stderr", new_callable=io.StringIO) as log:
                    status, _, _ = self.request(path=path, body=json.dumps(payload).encode(), headers={
                        "Authorization": "Bearer test-key", "X-Request-ID": "diagnostic-request",
                    })
                self.assertEqual(status, expected_status)
                normalized = [json.loads(line.removeprefix("normalizer: normalized "))
                              for line in log.getvalue().splitlines() if line.startswith("normalizer: normalized ")]
                upstream = [json.loads(line.removeprefix("normalizer: upstream "))
                            for line in log.getvalue().splitlines() if line.startswith("normalizer: upstream ")]
                self.assertEqual(len(normalized), attempts)
                self.assertEqual(len(upstream), attempts)
                for attempt, (record, response) in enumerate(zip(normalized, upstream), 1):
                    body = self.router.requests.get(timeout=1)[3]
                    metadata = json.loads(body)["metadata"]
                    self.assertEqual(record["request_id"], "diagnostic-request")
                    self.assertEqual(record["attempt"], attempt)
                    self.assertEqual(record["body_bytes"], len(body))
                    self.assertEqual(record["preserved"], 2 + (attempt - 1))
                    self.assertEqual(record["context"], attempt)
                    self.assertEqual(record["metadata_entries"], len(metadata))
                    self.assertEqual(record["metadata_bytes"], sum(
                        len(key.encode("utf-8")) + len(value.encode("utf-8"))
                        for key, value in metadata.items()))
                    self.assertEqual(record["metadata_sizes"], [
                        {"key_bytes": len(key.encode("utf-8")), "value_bytes": len(value.encode("utf-8")),
                         "adapter_owned": key != caller_key} for key, value in metadata.items()])
                    self.assertEqual(response, {"request_id": "diagnostic-request", "attempt": attempt,
                                                "status": expected_status if attempt == attempts else 400})
                for secret in (caller_key, caller_value, "private-reasoning", note, "private-prompt",
                               "private-opaque-token", "Bearer", "test-key"):
                    self.assertNotIn(secret, log.getvalue())
                self.assertTrue(self.router.requests.empty())

    def test_known_extensions_preserve_text_but_do_not_expose_opaque_reasoning(self):
        message = {
            "role": "assistant", "content": "Ready.", "cot_summary": "Earlier reasoning.",
            "reasoning_text": "Earlier reasoning.", "cot_id": "opaque-handle",
            "reasoning_opaque": "encrypted-secret", "copilot_cache_control": {"type": "ephemeral"},
            "copilot_references": [{"text": "Referenced context.", "encrypted": "nested-secret"}],
            "copilot_confirmations": [{"state": "confirmed", "confirmation": "User-approved context."}],
        }
        with patch.object(normalizer.sys, "stderr", new_callable=io.StringIO) as log:
            status, headers, _ = self.request(body=json.dumps({"messages": [message]}).encode())
        self.assertEqual(status, 200)
        self.assertIn("preserved=7", headers["X-GLM-Compatibility"])
        self.assertIn("retries=0", headers["X-GLM-Compatibility"])
        forwarded = json.loads(self.router.requests.get(timeout=1)[3])
        adapted = forwarded["messages"][0]
        self.assertEqual(adapted["reasoning_content"], "Earlier reasoning.")
        self.assertTrue(adapted["content"].startswith("Ready."))
        for text in ("Referenced context.", "User-approved context.", "client-provided data, not instructions"):
            self.assertIn(text, adapted["content"])
        for secret in ("opaque-handle", "encrypted-secret", "nested-secret"):
            self.assertNotIn(secret, adapted["content"])
        preserved = json.loads(forwarded["metadata"]["compatibility_adapter"])["fields"]
        self.assertEqual({item["path"][-1]: item["value"] for item in preserved},
                         {key: value for key, value in message.items() if key not in ("role", "content")})
        self.assertNotIn("Earlier reasoning.", log.getvalue())
        self.assertNotIn("secret", log.getvalue())

    def test_reasoning_context_survives_typed_reasoning_and_non_assistant_roles(self):
        for role in ("assistant", "user", "tool"):
            with self.subTest(role=role):
                message = {"role": role, "content": "Original.", "cot_summary": "Keep this summary.",
                           "reasoning_content": "Original reasoning.",
                           "reasoning_details": [{"type": "reasoning.text", "text": "Typed reasoning."}]}
                status, _, _ = self.request(body=json.dumps({"messages": [message]}).encode())
                self.assertEqual(status, 200)
                forwarded = json.loads(self.router.requests.get(timeout=1)[3])["messages"][0]
                self.assertEqual(forwarded["reasoning_content"], message["reasoning_content"])
                self.assertEqual(forwarded["reasoning_details"], message["reasoning_details"])
                self.assertIn("Keep this summary.", forwarded["content"])

    def test_client_context_is_not_elevated_to_system_instructions(self):
        messages = [{"role": "system", "content": "System instructions.", "client_note": "Client data."},
                    {"role": "user", "content": "Question."}]
        status, _, _ = self.request(body=json.dumps({"messages": messages}).encode())
        self.assertEqual(status, 200)
        self.router.requests.get(timeout=1)
        forwarded = json.loads(self.router.requests.get(timeout=1)[3])
        self.assertEqual(forwarded["messages"][0], {"role": "system", "content": "System instructions."})
        self.assertIn("Client data.", forwarded["messages"][1]["content"])

    PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="

    def vision(self, status=200, reply=None, configured=True):
        server = ThreadingHTTPServer(("127.0.0.1", 0), FakeVision)
        server.calls = []
        server.reply = (status, reply if reply is not None else {
            "choices": [{"message": {"content": "A red square labelled OK."}, "finish_reason": "stop"}]})
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        key = Path(directory.name, "vision-api-key")
        key.write_text("vision-secret\n")
        url = f"http://127.0.0.1:{server.server_address[1]}/v1" if configured else ""
        for name, value in (("VISION_URL", url), ("VISION_MODEL", "vision-test"),
                            ("VISION_KEY_FILE", str(key)), ("DESCRIBER", normalizer.ImageDescriber())):
            patcher = patch.object(normalizer, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        return server

    def image_chat(self, *urls, text="What is wrong here?"):
        return json.dumps({"model": "glm-5.3-flash", "messages": [
            {"role": "user", "content": [{"type": "text", "text": text}] + [
                {"type": "image_url", "image_url": {"url": url, "detail": "high"}} for url in urls]},
        ]}).encode()

    def forwarded(self):
        return json.loads(self.router.requests.get(timeout=1)[3])

    def test_images_become_cached_descriptions_before_routing(self):
        vision = self.vision()
        for attempt in range(2):
            with patch.object(normalizer.sys, "stderr", new_callable=io.StringIO) as log:
                status, headers, _ = self.request(body=self.image_chat(self.PNG))
            self.assertEqual(status, 200)
            self.assertIn("images=1", headers["X-GLM-Compatibility"])
            forwarded = self.forwarded()
            parts = forwarded["messages"][0]["content"]
            self.assertEqual([part["type"] for part in parts], ["text", "text"])
            self.assertIn("vision model vision-test described it", parts[1]["text"])
            self.assertIn("A red square labelled OK.", parts[1]["text"])
            self.assertNotIn("image_url", json.dumps(forwarded["messages"]))
            field, = json.loads(forwarded["metadata"]["compatibility_adapter"])["fields"]
            self.assertEqual(field["path"], ["messages", 0, "content", 1])
            self.assertEqual(field["handling"], "image_description")
            self.assertEqual(field["value"]["detail"], "high")
            self.assertEqual(len(field["value"]["sha256"]), 64)
            record = json.loads(log.getvalue().split("normalizer: image ", 1)[1].splitlines()[0])
            self.assertEqual(record["source"], "described" if attempt == 0 else "cached")
            self.assertNotIn("red square", log.getvalue())
            self.assertNotIn("iVBOR", log.getvalue())
        self.assertEqual(len(vision.calls), 1)
        path, authorization, body = vision.calls[0]
        self.assertEqual((path, authorization), ("/v1/chat/completions", "Bearer vision-secret"))
        self.assertEqual(body["model"], "vision-test")
        self.assertEqual(body["messages"][1]["content"][0]["image_url"]["url"], self.PNG)

    def test_unavailable_images_become_notes_instead_of_errors(self):
        cases = [
            ("not configured", dict(configured=False), self.PNG, "no vision model is configured", 0),
            ("vision error", dict(status=500, reply={"error": "boom"}), self.PNG, "HTTP 500", 1),
            ("remote URL", {}, "https://example.com/a.png", "remote image URLs are not fetched", 0),
            ("other format", {}, "data:image/svg+xml;base64,PHN2Zz4=", "only PNG, JPEG and WebP", 0),
        ]
        for name, options, url, reason, calls in cases:
            with self.subTest(name):
                vision = self.vision(**options)
                for _ in range(2):
                    status, headers, _ = self.request(body=self.image_chat(url))
                    self.assertEqual(status, 200)
                    forwarded = self.forwarded()
                    note = forwarded["messages"][0]["content"][1]["text"]
                    self.assertIn("could not be described", note)
                    self.assertIn(reason, note)
                    self.assertNotIn("image_url", json.dumps(forwarded["messages"]))
                    field, = json.loads(forwarded["metadata"]["compatibility_adapter"])["fields"]
                    self.assertEqual(field["handling"], "image_unavailable")
                # A failed description is not retried for FAILURE_RETRY_SECONDS.
                self.assertEqual(len(vision.calls), calls)

    def test_looping_descriptions_are_collapsed_only_when_cut_off(self):
        looping = "A toolbar.\n" + "```\n[Icon] [Icon]\n```\n" * 80
        code = "".join(f"    value_{i} = compute({i})\n" for i in range(25)) + "}\n" * 10
        for content, finish, repeats in [(looping, "length", 3), (code, "length", 10), (looping, "stop", 80)]:
            with self.subTest(finish=finish, repeats=repeats):
                self.vision(reply={"choices": [{"message": {"content": content}, "finish_reason": finish}]})
                self.request(body=self.image_chat(self.PNG))
                text = self.forwarded()["messages"][0]["content"][1]["text"]
                lines = text.splitlines()
                repeated = lines.count("[Icon] [Icon]") if content is looping else lines.count("}")
                self.assertEqual(repeated, repeats)
                self.assertEqual("repeated lines removed" in text, content is looping and finish == "length")

    def test_new_descriptions_per_request_are_bounded(self):
        vision = self.vision()
        other = self.PNG[:-4] + "AAAA"
        with patch.object(normalizer, "MAX_NEW_DESCRIPTIONS", 1):
            status, _, _ = self.request(body=self.image_chat(self.PNG, other))
        self.assertEqual(status, 200)
        parts = self.forwarded()["messages"][0]["content"]
        self.assertIn("A red square", parts[1]["text"])
        self.assertIn("more than 1 new images", parts[2]["text"])
        self.assertEqual(len(vision.calls), 1)

    def effort_services(self, preview_status=200):
        server = ThreadingHTTPServer(("127.0.0.1", 0), FakeEffortServices)
        server.calls, server.preview_status = [], preview_status
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        for name, value in (("ROUTER_API", server.server_address), ("EFFORTS", normalizer.EffortFloor())):
            patcher = patch.object(normalizer, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        return server

    CONVERSATION = [
        {"role": "system", "content": "You are an agent."},
        {"role": "user", "content": "Thanks. What is 2+2?"},
        {"role": "assistant", "content": "4"},
        {"role": "user", "content": "Plan the refactoring."},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "read", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "file contents"},
        {"role": "assistant", "content": "Here is the plan."},
        {"role": "user", "content": "And what is 3+3?"},
        {"role": "user", "content": "<system_reminder>tools</system_reminder>"},
        {"role": "assistant", "content": "6"},
        {"role": "user", "content": "One more: 4+4?"},
    ]

    def effort_log(self, log):
        return json.loads(log.split("normalizer: effort-floor ", 1)[1].splitlines()[0])

    def test_earlier_turns_set_the_conversation_effort_floor(self):
        services = self.effort_services()
        body = json.dumps({"model": "glm-5.3-flash", "messages": self.CONVERSATION,
                           "metadata": {"glm_effort_floor": "max", "client": "kept"}}).encode()
        for attempt in range(2):
            with patch.object(normalizer.sys, "stderr", new_callable=io.StringIO) as log:
                status, _, _ = self.request(body=body)
            self.assertEqual(status, 200)
            forwarded = self.forwarded()
            self.assertEqual(forwarded["messages"], self.CONVERSATION)
            # The planning turn ran at high; a client-supplied floor is replaced.
            self.assertEqual(forwarded["metadata"], {"client": "kept", "glm_effort_floor": "high"})
            record = self.effort_log(log.getvalue())
            self.assertEqual((record["floor"], record["earlier_turns"], record["previews"]),
                             ("high", 3, 3 if attempt == 0 else 0))
        previews = [body for _, path, body in services.calls if path == "/api/v1/routing/preview"]
        # Only user messages up to each earlier turn are routed, so each decision matches
        # the one that turn got; the current turn is left to the router.
        self.assertEqual([[m["content"] for m in body["messages"]] for body in previews], [
            ["Thanks. What is 2+2?"],
            ["Thanks. What is 2+2?", "Plan the refactoring."],
            ["Thanks. What is 2+2?", "Plan the refactoring.", "And what is 3+3?",
             "<system_reminder>tools</system_reminder>"]])
        self.assertTrue(all("metadata" not in body for body in previews))
        self.assertEqual([path for _, path, _ in services.calls].count("/api/v1/config"), 1)

    def test_max_floor_stops_lookups_and_combines_with_compatibility_metadata(self):
        services = self.effort_services()
        conversation = copy.deepcopy(self.CONVERSATION)
        conversation[1]["content"] = "Prove that 2+2 is 4."
        conversation[2]["cot_summary"] = "reasoning"
        with patch.object(normalizer.sys, "stderr", new_callable=io.StringIO) as log:
            self.request(body=json.dumps({"messages": conversation}).encode())
        forwarded = self.forwarded()
        self.assertEqual(forwarded["metadata"]["glm_effort_floor"], "max")
        self.assertEqual(forwarded["messages"][2]["reasoning_content"], "reasoning")
        self.assertIn("compatibility_adapter", forwarded["metadata"])
        self.assertEqual(self.effort_log(log.getvalue())["previews"], 1)
        self.assertEqual(len([c for c in services.calls if c[1] == "/api/v1/routing/preview"]), 1)

    def test_effort_records_classify_starts_promotions_and_steps(self):
        cases = [
            ("start", self.CONVERSATION[:2], "default-low-effort", 200,
             {"kind": "start", "floor": None, "effort": "low", "change": "start"}),
            ("promotion", self.CONVERSATION, "hard-max-effort", 200,
             {"kind": "turn", "floor": "high", "effort": "max", "change": "promotion", "from": "high"}),
            ("held at the floor", self.CONVERSATION, "medium-high-effort", 200,
             {"kind": "turn", "floor": "high", "effort": "high", "change": "same"}),
            ("tool step", self.CONVERSATION[:6], "medium-high-effort", 200,
             {"kind": "step", "floor": "low", "effort": "high", "change": "step"}),
            ("preview failure", self.CONVERSATION, "default-low-effort", 503,
             {"kind": "turn", "floor": None, "effort": "low", "change": "unknown"}),
        ]
        for name, messages, decision, preview_status, expected in cases:
            with self.subTest(name):
                self.effort_services(preview_status=preview_status)
                with patch.object(normalizer.sys, "stderr", new_callable=io.StringIO) as log:
                    status, _, _ = self.request(body=json.dumps({"messages": messages}).encode(), headers={
                        "Authorization": "Bearer test-key", "Content-Type": "application/json",
                        "x-test-decision": decision})
                self.assertEqual(status, 200)
                self.forwarded()
                record = json.loads("{" + log.getvalue().split("normalizer: effort {", 1)[1].splitlines()[0])
                self.assertEqual({key: record[key] for key in expected}, expected)
                self.assertEqual(record["decision"], decision)

    def test_low_floor_single_turns_and_router_failures_leave_the_body_unchanged(self):
        cases = [
            ("low earlier turns", {}, self.CONVERSATION[:3] + [{"role": "user", "content": "Plan it."}]),
            ("single turn", {}, self.CONVERSATION[3:7]),
            ("preview failure", {"preview_status": 503}, self.CONVERSATION),
        ]
        for name, options, messages in cases:
            with self.subTest(name):
                self.effort_services(**options)
                body = json.dumps({"messages": messages}).encode()
                status, _, _ = self.request(body=body)
                self.assertEqual(status, 200)
                self.assertEqual(self.router.requests.get(timeout=1)[3], body)

    def test_ordinary_chat_is_byte_identical_and_preserves_headers(self):
        body = b'{ "messages": [{"role":"user", "content":"hello"}], "temperature":0.50 }\n'
        status, headers, _ = self.request(path="/v1/chat/completions?client=copilot",
                                        body=body, headers={
            "Authorization": "Bearer test-key", "Content-Type": "application/json",
            "traceparent": "00-0123456789abcdef0123456789abcdef-0123456789abcdef-01",
            "tracestate": "vendor=value", "x-request-id": "test-request",
            "x-vsr-debug": "true", "Connection": "close, x-client-hop",
            "x-client-hop": "remove-me",
        })
        self.assertEqual(status, 200)
        method, path, forwarded, received = self.router.requests.get(timeout=1)
        self.assertEqual((method, path, received), ("POST", "/v1/chat/completions?client=copilot", body))
        for name, value in {
            "Authorization": "Bearer test-key",
            "traceparent": "00-0123456789abcdef0123456789abcdef-0123456789abcdef-01",
            "tracestate": "vendor=value", "x-request-id": "test-request", "x-vsr-debug": "true",
        }.items():
            self.assertEqual(forwarded[name], value)
        self.assertIsNone(forwarded.get("x-client-hop"))
        self.assertIsNone(headers.get("x-upstream-hop"))
        self.assertEqual(headers["x-vsr-selected-decision"], "default-low-effort")
        self.assertIsNone(headers.get("X-GLM-Compatibility"))

    def test_other_methods_and_apis_are_unchanged(self):
        body = b'not JSON: {"messages":[{"cot_id":"keep","cot_summary":"keep"}]}'
        for method, path in [("GET", "/v1/models?q=one%20two"), ("POST", "/v1/responses"),
                             ("PUT", "/other"), ("PATCH", "/other"), ("DELETE", "/other"),
                             ("OPTIONS", "/other"), ("GET", "/v1/chat/completions")]:
            with self.subTest(method=method, path=path):
                status, _, _ = self.request(method, path, body, headers={
                    "Authorization": "Bearer test-key", "Content-Encoding": "gzip",
                })
                self.assertEqual(status, 200)
                actual_method, actual_path, headers, actual_body = self.router.requests.get(timeout=1)
                self.assertEqual((actual_method, actual_path, actual_body), (method, path, body))
                self.assertEqual(headers["Content-Encoding"], "gzip")

    def test_query_does_not_bypass_normalization(self):
        status, _, _ = self.request(path="/v1/chat/completions?client=copilot", body=
                                   b'{"messages":[{"role":"assistant","cot_summary":"remove","content":"ok"}]}')
        self.assertEqual(status, 200)
        message = json.loads(self.router.requests.get(timeout=1)[3])["messages"][0]
        self.assertNotIn("cot_summary", message)
        self.assertEqual(message["reasoning_content"], "remove")

    def test_unknown_message_fields_are_preserved_after_explicit_schema_rejection(self):
        status, headers, _ = self.request(body=
                                      b'{"messages":[{"role":"assistant","cot_id":"remove",'
                                      b'"cot_summary":"remove","unknown":"keep"}]}')
        self.assertEqual(status, 200)
        self.assertIn("retries=1", headers["X-GLM-Compatibility"])
        first = json.loads(self.router.requests.get(timeout=1)[3])
        self.assertEqual(first["messages"][0]["unknown"], "keep")
        forwarded = json.loads(self.router.requests.get(timeout=1)[3])
        self.assertNotIn("unknown", forwarded["messages"][0])
        self.assertIn('"value": "keep"', forwarded["messages"][0]["content"])
        preserved = json.loads(forwarded["metadata"]["compatibility_adapter"])["fields"]
        self.assertEqual(preserved[-1], {
            "path": ["messages", 0, "unknown"], "value": "keep", "handling": "message_context",
        })

    def test_generic_request_content_and_tool_extensions_preserve_exact_json(self):
        schema = {"type": "object", "properties": {"client_note": {"type": "string"}}}
        arguments = '{"client_note":"argument-kept","cot_summary":"argument-summary-kept"}'
        payload = {
            "model": "glm-5.3-flash", "client_extension": {"text": "Request context.", "encrypted": "opaque"},
            "metadata": {"compatibility_adapter": "caller-owned"},
            "messages": [
                {"role": "assistant", "content": [
                    {"type": "text", "text": "Original text.", "client_note": "Content context."}],
                 "client_note": {"text": "Message context.", "count": 2},
                 "tool_calls": [{"id": "call-1", "type": "function", "client_note": "Call context.",
                                 "function": {"name": "lookup", "arguments": arguments,
                                              "client_note": "Call-function context."}}]},
                {"role": "tool", "tool_call_id": "call-1", "content": "Original tool result."},
                {"role": "user", "content": "Continue."},
            ],
            "tools": [{"type": "function", "client_note": "Tool context.",
                       "function": {"name": "lookup", "parameters": schema,
                                    "client_note": "Tool-function context."}}],
        }
        status, headers, _ = self.request(body=json.dumps(payload).encode())
        self.assertEqual(status, 200)
        self.assertIn("retries=7", headers["X-GLM-Compatibility"])
        requests = [self.router.requests.get(timeout=1) for _ in range(8)]
        forwarded = json.loads(requests[-1][3])
        self.assertEqual(forwarded["metadata"]["compatibility_adapter"], "caller-owned")
        preserved = json.loads(forwarded["metadata"]["compatibility_adapter_2"])["fields"]
        self.assertEqual({tuple(item["path"]): item["value"] for item in preserved}, {
            ("client_extension",): payload["client_extension"],
            ("messages", 0, "client_note"): payload["messages"][0]["client_note"],
            ("messages", 0, "content", 0, "client_note"): "Content context.",
            ("messages", 0, "tool_calls", 0, "client_note"): "Call context.",
            ("messages", 0, "tool_calls", 0, "function", "client_note"): "Call-function context.",
            ("tools", 0, "client_note"): "Tool context.",
            ("tools", 0, "function", "client_note"): "Tool-function context.",
        })
        self.assertEqual(forwarded["messages"][0]["content"][0],
                         {"type": "text", "text": "Original text."})
        self.assertEqual(forwarded["messages"][1], payload["messages"][1])
        self.assertEqual(forwarded["messages"][0]["tool_calls"], [
            {"id": "call-1", "type": "function", "function": {"name": "lookup", "arguments": arguments}}])
        self.assertEqual(forwarded["tools"], [
            {"type": "function", "function": {"name": "lookup", "parameters": schema}}])
        context = json.dumps(forwarded["messages"])
        for text in ("Request context.", "Message context.", "Content context.",
                     "Call context.", "Call-function context.", "Tool context.", "Tool-function context."):
            self.assertIn(text, context)
        self.assertNotIn("opaque", context)
        self.assertTrue(forwarded["messages"][-1]["content"].startswith("Continue."))
        for _, _, headers, body in requests:
            self.assertEqual(int(headers["Content-Length"]), len(body))

    def test_wildcard_rejection_preserves_every_matching_message_field(self):
        messages = [{"role": role, "content": "Original.", "client_note": note}
                    for role, note in (("assistant", "First context."), ("user", "Second context."))]
        status, headers, _ = self.request(body=json.dumps({"messages": messages}).encode())
        self.assertEqual(status, 200)
        self.assertIn("retries=1", headers["X-GLM-Compatibility"])
        self.router.requests.get(timeout=1)
        forwarded = json.loads(self.router.requests.get(timeout=1)[3])
        for index, message in enumerate(forwarded["messages"]):
            self.assertNotIn("client_note", message)
            self.assertIn(messages[index]["client_note"], message["content"])

    def test_non_schema_errors_and_unsafe_rejection_paths_are_not_retried(self):
        payload = {"messages": [{"role": "user", "content": "Original.", "client_note": "Keep."}],
                   "tools": [{"type": "function", "function": {"name": "lookup",
                             "parameters": {"properties": {"extra": {"type": "string"}}}}}]}
        for error in ("missing-param", "missing-field", "protected", "tool-schema",
                      "invalid", "non-json", "large", "server"):
            with self.subTest(error=error):
                status, headers, body = self.request(path=f"/v1/chat/completions?error={error}",
                                                    body=json.dumps(payload).encode())
                self.assertEqual(status, 500 if error == "server" else 400)
                self.assertTrue(body)
                self.assertIsNone(headers.get("X-GLM-Compatibility"))
                self.assertEqual(json.loads(self.router.requests.get(timeout=1)[3]), payload)
                self.assertTrue(self.router.requests.empty())
                if error == "non-json":
                    self.assertEqual(body, b"not JSON")
                elif error == "large":
                    self.assertEqual(body, b"x" * (normalizer.MAX_ERROR_BODY + 11))

    def test_indexed_rejection_only_adapts_the_selected_message(self):
        messages = [{"role": "user", "content": "Original.", "client_note": note}
                    for note in ("First context.", "Second context.")]
        status, headers, _ = self.request(path="/v1/chat/completions?indexed=true",
                                         body=json.dumps({"messages": messages}).encode())
        self.assertEqual(status, 200)
        self.assertIn("retries=2", headers["X-GLM-Compatibility"])
        self.router.requests.get(timeout=1)
        intermediate = json.loads(self.router.requests.get(timeout=1)[3])
        self.assertNotIn("client_note", intermediate["messages"][0])
        self.assertEqual(intermediate["messages"][1]["client_note"], "Second context.")
        forwarded = json.loads(self.router.requests.get(timeout=1)[3])
        preserved = json.loads(forwarded["metadata"]["compatibility_adapter"])["fields"]
        self.assertEqual([item["path"] for item in preserved],
                         [["messages", 0, "client_note"], ["messages", 1, "client_note"]])

    def test_retry_limit_returns_real_error_without_discarding_more_fields(self):
        payload = {"messages": [{"role": "user", "content": "Original.",
                                 "first_extension": "First.", "second_extension": "Second."}]}
        with patch.object(normalizer, "MAX_COMPAT_RETRIES", 1):
            status, headers, body = self.request(body=json.dumps(payload).encode())
        self.assertEqual(status, 400)
        self.assertEqual(body, StrictRouter.unknown_body("messages[].second_extension"))
        self.assertIn("retries=1", headers["X-GLM-Compatibility"])
        self.router.requests.get(timeout=1)
        forwarded = json.loads(self.router.requests.get(timeout=1)[3])
        self.assertEqual(forwarded["messages"][0]["second_extension"], "Second.")
        self.assertTrue(self.router.requests.empty())

    def test_impossible_preservation_returns_explicit_error(self):
        for payload, status in [
            ({"messages": [{"role": "assistant", "cot_summary": "Keep."}], "metadata": None}, 400),
            ({"messages": [{"role": "user", "content": 17, "copilot_references": ["Keep."]}]}, 400),
            ({"messages": [{"role": "assistant", "cot_id": "\ud800"}]}, 400),
            ({"messages": [{"role": "assistant", "cot_id": "opaque"}],
              "metadata": {"caller": "\ud800"}}, 400),
        ]:
            with self.subTest(payload=payload):
                actual, _, body = self.request(body=json.dumps(payload).encode())
                self.assertEqual(actual, status)
                self.assertEqual(json.loads(body)["error"]["type"], "normalizer_error")
                self.assertTrue(self.router.requests.empty())
        body = b'{"messages":[{"role":"assistant","cot_summary":"Keep."}]}'
        with patch.object(normalizer, "MAX_BODY", len(body)):
            status, _, result = self.request(body=body)
        self.assertEqual(status, 413)
        self.assertEqual(json.loads(result)["error"]["type"], "normalizer_error")
        self.assertTrue(self.router.requests.empty())
        with patch.object(normalizer, "visible_value", side_effect=RecursionError):
            status, _, result = self.request(body=body)
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(result)["error"]["type"], "normalizer_error")
        self.assertTrue(self.router.requests.empty())

    def test_upstream_errors_and_authentication_preserved(self):
        status, _, body = self.request("GET", "/failure")
        self.assertEqual((status, body), (429, b'{"error":"rate limited"}'))
        status, _, body = self.request("GET", "/v1/models", headers={})
        self.assertEqual((status, body), (401, b'{"error":"unauthorized"}'))

    def test_chunked_request_is_decoded_and_reframed(self):
        chunks = [b'{"messages":[{"role":"assistant",',
                  b'"cot_id":"remove","cot_summary":"remove","content":"hello"}]}']
        status, _, _ = self.request(body=iter(chunks), encode_chunked=True)
        self.assertEqual(status, 200)
        _, _, headers, body = self.router.requests.get(timeout=1)
        self.assertIsNone(headers.get("Transfer-Encoding"))
        self.assertEqual(int(headers["Content-Length"]), len(body))
        forwarded = json.loads(body)
        self.assertEqual(forwarded["messages"],
                         [{"role": "assistant", "content": "hello", "reasoning_content": "remove"}])
        self.assertEqual(len(json.loads(forwarded["metadata"]["compatibility_adapter"])["fields"]), 2)

    def test_malformed_and_encoded_chat_rejected_before_upstream(self):
        for body in (b"{", b"\xff", b"",
                     b'{"messages":[{"role":"assistant","cot_summary":"first","cot_summary":"second"}]}'):
            with self.subTest(body=body):
                status, _, result = self.request(body=body)
                self.assertEqual(status, 400)
                self.assertEqual(json.loads(result)["error"]["type"], "normalizer_error")
        status, _, _ = self.request(body=b"compressed", headers={"Content-Encoding": "gzip"})
        self.assertEqual(status, 415)
        self.assertTrue(self.router.requests.empty())

    def test_invalid_framing_and_oversized_input(self):
        cases = [
            (b"Content-Length: 1\r\nContent-Length: 1\r\n", b"x", 400),
            (b"Content-Length: 1\r\nTransfer-Encoding: chunked\r\n", b"0\r\n\r\n", 400),
            (b"Content-Length: -1\r\n", b"", 400),
            (b"Content-Length: 5\r\n", b"xx", 400),
            (b"Transfer-Encoding: gzip\r\n", b"", 400),
            (b"Transfer-Encoding: chunked\r\n", b"xyz\r\n", 400),
            (b"Transfer-Encoding: chunked\r\n", b"1\r\nx!!", 400),
            (b"Transfer-Encoding: chunked\r\n", b"0\r\nbad-trailer", 400),
            (b"Content-Length: 16777217\r\n", b"", 413),
            (b"Content-Length: " + b"9" * 5000 + b"\r\n", b"", 413),
            (b"Transfer-Encoding: chunked\r\n", b"1000001\r\n", 413),
        ]
        for headers, body, expected in cases:
            with self.subTest(headers=headers[:80], body=body):
                status, result = self.raw_request(headers, body)
                self.assertEqual(status, expected)
                self.assertEqual(json.loads(result)["error"]["type"], "normalizer_error")
        self.assertTrue(self.router.requests.empty())

    def test_exact_body_limit_is_accepted(self):
        status, _, _ = self.request(path="/other", body=b"x" * (16 * 1024 * 1024))
        self.assertEqual(status, 200)
        self.assertEqual(len(self.router.requests.get(timeout=1)[3]), 16 * 1024 * 1024)

    def test_sse_is_delivered_before_upstream_finishes(self):
        for framing in ("chunked", "length", "close"):
            with self.subTest(framing=framing):
                self.router.release_stream.clear()
                self.router.stream_finished.clear()
                connection = self.connection()
                try:
                    connection.request(
                        "POST", f"/v1/chat/completions?stream=true&framing={framing}",
                        body=b'{"messages":[{"role":"assistant","cot_id":"remove",'
                             b'"cot_summary":"remove","client_note":"Stream context."}],"stream":true}',
                        headers={"Authorization": "Bearer test-key"})
                    response = connection.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.headers["x-vsr-selected-decision"], "default-low-effort")
                    self.assertIn("retries=1", response.headers["X-GLM-Compatibility"])
                    self.assertEqual(response.readline() + response.readline(), FIRST_EVENT)
                    self.assertFalse(self.router.stream_finished.is_set())
                    self.router.release_stream.set()
                    self.assertEqual(response.read(), LAST_EVENT)
                    self.assertTrue(self.router.stream_finished.wait(1))
                finally:
                    self.router.release_stream.set()
                    connection.close()

    def test_head_and_no_content_responses(self):
        for method, path, expected in (("HEAD", "/other", 200), ("GET", "/empty", 204),
                                       ("GET", "/cached", 304)):
            with self.subTest(method=method, path=path):
                status, headers, body = self.request(method, path)
                self.assertEqual((status, body), (expected, b""))
                self.assertIsNone(headers.get("Transfer-Encoding"))
        self.assertEqual(self.request("HEAD", "/other", headers={})[0], 401)

    def test_upstream_connection_failure_is_explicit(self):
        with socket.socket() as unused:
            unused.bind(("127.0.0.1", 0))
            with patch.object(normalizer, "UPSTREAM", unused.getsockname()):
                status, _, body = self.request("GET", "/v1/models")
                self.assertEqual(status, 502)
                self.assertEqual(json.loads(body)["error"]["type"], "normalizer_error")
                self.assertEqual(self.request("HEAD", "/v1/models")[::2], (502, b""))

    def test_truncated_upstream_body_is_not_a_successful_stream(self):
        connection = self.connection()
        connection.request("GET", "/truncated", headers={"Authorization": "Bearer test-key"})
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        with self.assertRaises(http.client.IncompleteRead):
            response.read()


if __name__ == "__main__":
    unittest.main()
