import socket
import tempfile
import unittest
import http.client
import json

from pathlib import Path
from types import SimpleNamespace
from ai_factory.gateway import serve


class UnixHTTP(http.client.HTTPConnection):

    def __init__(self, path):
        super().__init__("localhost", timeout=5)
        self.path = path

    def connect(self):
        self.sock = socket.socket(
            socket.AF_UNIX, socket.SOCK_STREAM
        )
        self.sock.settimeout(5)
        self.sock.connect(str(self.path))


class GatewayDiagnosticTests(unittest.TestCase):

    def test_concurrent_rejection_counted(self):
        provider = SimpleNamespace(
            cfg=SimpleNamespace(
                max_request_bytes=65536,
                model="gpt-6.3-astra"
            )
        )

        with tempfile.TemporaryDirectory() as root:
            with serve(Path(root), provider, 1, "test") as (
                folder, gateway
            ):
                gateway.guard.acquire()
                gateway.wait_slot.acquire()

                conn = UnixHTTP(folder / "gateway.sock")

                try:
                    conn.request(
                        "POST",
                        "/v1/responses",
                        body=json.dumps({"input": "test"}),
                        headers={
                            "Content-Type": "application/json"
                        }
                    )

                    response = conn.getresponse()
                    response.read()

                    self.assertEqual(response.status, 429)

                    snapshot = gateway.diagnostic_snapshot()

                    self.assertEqual(
                        snapshot["concurrent_denied"], 1
                    )

                    self.assertEqual(
                        snapshot["http_status_counts"][429], 1
                    )

                finally:
                    conn.close()
                    gateway.wait_slot.release()
                    gateway.guard.release()

    def test_http_status_counted(self):
        provider = SimpleNamespace(
            cfg=SimpleNamespace(model="gpt-6.3-astra")
        )

        with tempfile.TemporaryDirectory() as root:
            with serve(Path(root), provider, 1, "test") as (
                folder, gateway
            ):
                conn = UnixHTTP(folder / "gateway.sock")

                try:
                    conn.request("GET", "/v1/models")
                    response = conn.getresponse()
                    response.read()

                    self.assertEqual(response.status, 200)

                    snapshot = gateway.diagnostic_snapshot()

                    self.assertEqual(
                        snapshot["http_status_counts"][200], 1
                    )

                    self.assertEqual(
                        snapshot["concurrent_denied"], 0
                    )

                finally:
                    conn.close()
