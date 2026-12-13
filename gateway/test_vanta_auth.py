"""Tests for the VantaMCPd forwardAuth check (standard library)."""
import base64
import http.client
import importlib.util
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

spec = importlib.util.spec_from_file_location("vanta_auth", Path(__file__).with_name("vanta-auth.py"))
vanta_auth = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vanta_auth)

TOKEN = "s3cret-token"


def basic(user, password):
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


class VantaAuthTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), vanta_auth.Handler)
        cls.server.token = TOKEN.encode()
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def call(self, authorization=None, uri="/mcp", method="GET"):
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        headers = {"X-Forwarded-Uri": uri, "X-Forwarded-Method": "POST"}
        if authorization is not None:
            headers["Authorization"] = authorization
        connection.request(method, "/", headers=headers)
        response = connection.getresponse()
        response.read()
        connection.close()
        return response.status, response.getheader("WWW-Authenticate")

    def test_bearer_token_is_accepted(self):
        self.assertEqual(self.call(f"Bearer {TOKEN}")[0], 204)
        self.assertEqual(self.call(f"bearer   {TOKEN}  ", method="POST")[0], 204)

    def test_basic_password_is_accepted_with_any_user(self):
        self.assertEqual(self.call(basic("me", TOKEN), uri="/vanta/")[0], 204)
        self.assertEqual(self.call(basic("", TOKEN), uri="/vanta/api/stream")[0], 204)

    def test_rejections_challenge_by_route(self):
        self.assertEqual(self.call(), (401, 'Bearer realm="vanta"'))
        self.assertEqual(self.call(uri="/vanta/"), (401, 'Basic realm="vanta", charset="UTF-8"'))
        for header in (f"Bearer {TOKEN}x", "Bearer ", basic(TOKEN, "wrong"), basic("me", ""),
                       "Basic not-base64!", f"Token {TOKEN}", TOKEN, "Bearer " + "x" * 5000):
            with self.subTest(header=header[:40]):
                self.assertEqual(self.call(header)[0], 401)

    def test_head_and_other_methods(self):
        self.assertEqual(self.call(f"Bearer {TOKEN}", method="DELETE")[0], 204)
        self.assertEqual(self.call(method="HEAD")[0], 401)

    def test_load_token(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "token"
            path.write_text(f"  {TOKEN}\n")
            self.assertEqual(vanta_auth.load_token(path), TOKEN.encode())
            path.write_text("\n")
            with self.assertRaises(ValueError):
                vanta_auth.load_token(path)


if __name__ == "__main__":
    unittest.main()
