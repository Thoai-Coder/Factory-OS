import ast
import tempfile
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ai_factory.provider import Orimise, ProviderError
from ai_factory.store import Store


class CredentialReloadTests(unittest.TestCase):

    def setUp(self):
        self.provider = Orimise.__new__(Orimise)

        self.provider.cfg = SimpleNamespace(
            key_file="/unused/test.key",
            base_url="https://api.nghimmo.com/v1",
        )

        self.provider.key = "OLD_TEST_KEY"
        self.provider.store = Mock()
        self.provider.store.reserve.return_value = 1
        self.provider._validate = Mock(
            return_value=b"{}"
        )

    def request(self, key):
        response = Mock()
        response.status = 200
        response.read1.side_effect = [
            b'{"status":"completed","usage":{}}',
            b"",
        ]

        connection = Mock()
        connection.getresponse.return_value = response

        with patch(
            "ai_factory.provider.read_secret",
            return_value=key,
        ), patch(
            "ai_factory.provider.http.client.HTTPSConnection",
            return_value=connection,
        ):
            self.provider.send({})

        return connection.request.call_args.kwargs[
            "headers"
        ]["Authorization"]

    def test_new_key_used(self):
        self.assertEqual(
            self.request("NEW_TEST_KEY"),
            "Bearer NEW_TEST_KEY",
        )

    def test_second_rotation(self):
        self.assertEqual(
            self.request("FIRST_TEST_KEY"),
            "Bearer FIRST_TEST_KEY",
        )
        self.assertEqual(
            self.request("SECOND_TEST_KEY"),
            "Bearer SECOND_TEST_KEY",
        )

    def denied(self, value=None, error=None):
        with patch(
            "ai_factory.provider.read_secret",
            return_value=value,
            side_effect=error,
        ), patch(
            "ai_factory.provider.http.client.HTTPSConnection"
        ) as network:

            with self.assertRaises(ProviderError) as cm:
                self.provider.send({})

            self.assertEqual(cm.exception.category, "auth")
            network.assert_not_called()
            self.provider.store.reserve.assert_not_called()

    def test_missing_key(self):
        self.denied(error=FileNotFoundError())

    def test_permission_denied(self):
        self.denied(error=PermissionError())

    def test_invalid_key_file(self):
        self.denied(error=ValueError("TEST_RAW_SECRET"))

    def test_empty_key(self):
        self.denied("")

    def test_whitespace_key(self):
        self.denied("TEST KEY")

    def test_newline_key(self):
        self.denied("TEST\nKEY")

    def test_non_ascii_key(self):
        self.denied("TEST\u754c")

    def test_oversized_key(self):
        self.denied("A" * 8193)

    def test_non_string_key(self):
        self.denied(b"TEST")

    def test_no_cached_authorization(self):
        path = Path("src/ai_factory/provider.py")
        tree = ast.parse(path.read_text())

        methods = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef)
            and node.name == "send"
        ]

        self.assertTrue(methods)

        for method in methods:
            self.assertFalse(any(
                isinstance(node, ast.Attribute)
                and node.attr == "key"
                and isinstance(node.value, ast.Name)
                and node.value.id == "self"
                for node in ast.walk(method)
            ))

    def test_generic_recovery_reservation_denied(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp)

            with self.assertRaisesRegex(
                ValueError,
                "recovery_reservation_required",
            ):
                store.reserve(
                    SimpleNamespace(
                        max_requests_per_day=100
                    ),
                    None,
                    None,
                    "recovery_probe",
                    100,
                )

            rows = store.read(
                "SELECT COUNT(*) AS total FROM api_requests"
            )

            self.assertEqual(rows[0]["total"], 0)


if __name__ == "__main__":
    unittest.main()
