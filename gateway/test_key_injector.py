"""Tests for the gateway key injector (standard library)."""
import http.client
import importlib.util
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

spec = importlib.util.spec_from_file_location("key_injector", Path(__file__).with_name("key-injector.py"))
key_injector = importlib.util.module_from_spec(spec)
spec.loader.exec_module(key_injector)

MODEL_KEY = b"model-key"
VANTA_TOKEN = b"vanta-token"


class KeyInjectorTest(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), key_injector.Handler)
        self.server.keys = {"/model": MODEL_KEY, "/vanta": VANTA_TOKEN}
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def call(self, path, client="100.81.1.2", method="GET", authorization=None):
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        headers = {"X-Forwarded-Uri": "/v1/models"}
        if client is not None:
            headers["X-Forwarded-For"] = client
        if authorization is not None:
            headers["Authorization"] = authorization
        connection.request(method, path, headers=headers)
        response = connection.getresponse()
        response.read()
        connection.close()
        return response.status, response.getheader("Authorization")

    def test_injects_the_key_of_each_route(self):
        self.assertEqual(self.call("/model"), (200, "Bearer model-key"))
        self.assertEqual(self.call("/vanta", method="POST"), (200, "Bearer vanta-token"))
        self.assertEqual(self.call("/model", authorization="Bearer client-value"), (200, "Bearer model-key"))
        self.assertEqual(self.call("/model?x=1", client="127.0.0.1", method="DELETE")[0], 200)

    def test_refuses_clients_outside_the_tailnet(self):
        for client in (None, "", "192.168.1.20", "10.0.0.5", "100.128.0.1", "fd7a:115c:a1e0::1",
                       "100.81.1.2, 192.168.1.20", "not-an-ip"):
            with self.subTest(client=client):
                self.assertEqual(self.call("/model", client=client), (403, None))
        self.assertEqual(self.call("/vanta", client="192.168.1.20, 100.81.1.2"), (200, "Bearer vanta-token"))
        self.assertEqual(self.call("/model", client="::ffff:127.0.0.1")[0], 200)

    def test_unknown_and_unconfigured_routes(self):
        self.assertEqual(self.call("/other"), (404, None))
        self.assertEqual(self.call("/"), (404, None))
        self.server.keys["/vanta"] = None
        self.assertEqual(self.call("/vanta"), (503, None))
        self.assertEqual(self.call("/vanta", method="HEAD"), (503, None))

    def test_load_key(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "key"
            path.write_text("  secret-value\n")
            self.assertEqual(key_injector.load_key(path), b"secret-value")
            path.write_text("\n")
            self.assertIsNone(key_injector.load_key(path, required=False))
            for content in ("\n", "two words", "bad\r\nInjected: header"):
                path.write_text(content)
                with self.subTest(content=content), self.assertRaises(ValueError):
                    key_injector.load_key(path)


if __name__ == "__main__":
    unittest.main()
