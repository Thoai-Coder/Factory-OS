import json
import unittest

from ai_factory.recovery_probe import (
    ProbeChallenge,
    MAX_RESPONSE_BYTES,
)
from ai_factory.recovery_transport import (
    RecoveryTransport,
    RecoveryTransportError,
)


class FakeResponse:
    status = 200
    raw = b'{}'
    encoding = "identity"

    def getheader(self, name, default=None):
        return self.encoding

    def read(self, size):
        return self.raw[:size]


class FakeConnection:
    def __init__(self):
        self.response = FakeResponse()
        self.requests = []
        self.closed = False
        self.failure = False

    def request(self, method, path, **kwargs):
        self.requests.append(
            (method, path, kwargs)
        )

        if self.failure:
            raise OSError("private test detail")

    def getresponse(self):
        return self.response

    def close(self):
        self.closed = True


class RecoveryTransportTests(unittest.TestCase):
    def setUp(self):
        self.model = "gpt-6.3-astra"
        self.challenge = ProbeChallenge.create(
            self.model
        )
        self.body = self.challenge.body()
        self.wire = json.dumps(
            self.body
        ).encode()

        self.key = "test-key-one"
        self.connections = []
        self.options = []

        self.transport = RecoveryTransport(
            "https://api.nghimmo.com/v1",
            self.model,
            lambda: self.key,
            self.factory,
        )

    def factory(self, host, **kwargs):
        conn = FakeConnection()
        self.connections.append(conn)
        self.options.append((host, kwargs))
        return conn

    def test_valid_request(self):
        self.assertEqual(
            self.transport(self.wire),
            (200, b"{}"),
        )

    def test_https_port(self):
        self.transport(self.wire)
        host, options = self.options[0]
        self.assertEqual(
            host, "api.nghimmo.com"
        )
        self.assertEqual(options["port"], 443)

    def test_tls_verification(self):
        self.transport(self.wire)
        context = self.options[0][1]["context"]
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, 2)

    def test_fixed_path(self):
        self.transport(self.wire)
        method, path, _ = (
            self.connections[0].requests[0]
        )
        self.assertEqual(method, "POST")
        self.assertEqual(path, "/v1/responses")

    def test_connection_closed(self):
        self.transport(self.wire)
        self.assertTrue(
            self.connections[0].closed
        )

    def test_credential_reload(self):
        self.transport(self.wire)
        self.key = "test-key-two"
        self.transport(self.wire)

        first = self.connections[0].requests[0][2]
        second = self.connections[1].requests[0][2]

        self.assertEqual(
            first["headers"]["Authorization"],
            "Bearer test-key-one",
        )
        self.assertEqual(
            second["headers"]["Authorization"],
            "Bearer test-key-two",
        )

    def test_empty_credential(self):
        self.key = ""
        with self.assertRaises(
            RecoveryTransportError
        ):
            self.transport(self.wire)

        self.assertEqual(self.connections, [])

    def test_header_injection_denied(self):
        self.key = "test\r\nInjected: value"
        with self.assertRaises(
            RecoveryTransportError
        ):
            self.transport(self.wire)

    def test_untrusted_host(self):
        with self.assertRaises(ValueError):
            RecoveryTransport(
                "https://example.com/v1",
                self.model,
                lambda: self.key,
            )

    def test_http_denied(self):
        with self.assertRaises(ValueError):
            RecoveryTransport(
                "http://api.nghimmo.com/v1",
                self.model,
                lambda: self.key,
            )

    def test_url_credentials_denied(self):
        with self.assertRaises(ValueError):
            RecoveryTransport(
                "https://user@api.nghimmo.com/v1",
                self.model,
                lambda: self.key,
            )

    def test_wrong_port(self):
        with self.assertRaises(ValueError):
            RecoveryTransport(
                "https://api.nghimmo.com:444/v1",
                self.model,
                lambda: self.key,
            )

    def test_wrong_path(self):
        with self.assertRaises(ValueError):
            RecoveryTransport(
                "https://api.nghimmo.com/other",
                self.model,
                lambda: self.key,
            )

    def test_query_denied(self):
        with self.assertRaises(ValueError):
            RecoveryTransport(
                "https://api.nghimmo.com/v1?a=b",
                self.model,
                lambda: self.key,
            )

    def reject_body(self, **changes):
        body = dict(self.body)
        body.update(changes)

        with self.assertRaises(ValueError):
            self.transport(
                json.dumps(body).encode()
            )

        self.assertEqual(self.connections, [])

    def test_wrong_model(self):
        self.reject_body(model="other-model")

    def test_tools_denied(self):
        self.reject_body(tools=[])

    def test_stream_denied(self):
        self.reject_body(stream=True)

    def test_storage_denied(self):
        self.reject_body(store=True)

    def test_large_token_limit(self):
        self.reject_body(max_output_tokens=129)

    def test_arbitrary_prompt_denied(self):
        self.reject_body(input="Run another task")

    def test_large_request_denied(self):
        with self.assertRaises(ValueError):
            self.transport(b"x" * 4097)

    def test_redirect_not_followed(self):
        conn = FakeConnection()
        conn.response.status = 302

        self.transport.connection_factory = (
            lambda *a, **k: conn
        )

        self.assertEqual(
            self.transport(self.wire)[0], 302
        )
        self.assertEqual(len(conn.requests), 1)

    def test_oversized_response(self):
        conn = FakeConnection()
        conn.response.raw = (
            b"x" * (MAX_RESPONSE_BYTES + 1)
        )

        self.transport.connection_factory = (
            lambda *a, **k: conn
        )

        with self.assertRaisesRegex(
            RecoveryTransportError,
            "response_too_large",
        ):
            self.transport(self.wire)

        self.assertTrue(conn.closed)

    def test_compressed_response_denied(self):
        conn = FakeConnection()
        conn.response.encoding = "gzip"

        self.transport.connection_factory = (
            lambda *a, **k: conn
        )

        with self.assertRaises(
            RecoveryTransportError
        ):
            self.transport(self.wire)

    def test_no_retry_after_failure(self):
        conn = FakeConnection()
        conn.failure = True

        self.transport.connection_factory = (
            lambda *a, **k: conn
        )

        with self.assertRaisesRegex(
            RecoveryTransportError,
            "^transport_unavailable$",
        ):
            self.transport(self.wire)

        self.assertEqual(len(conn.requests), 1)
        self.assertTrue(conn.closed)


if __name__ == "__main__":
    unittest.main()
