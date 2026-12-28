import tempfile
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ai_factory.config import Config
from ai_factory.provider import Orimise, ProviderError


class CredentialTransportTests(unittest.TestCase):

    OLD = "synthetic-old-provider-key-17482"
    NEW = "synthetic-new-provider-key-93851"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.key_path = Path(self.tmp.name) / "provider.key"

        self.key_path.write_text(self.OLD)
        self.key_path.chmod(0o600)

        self.cfg = Config(
            mode="xpiki",
            engine="codex",
            base_url="https://api.xpiki.com/v1",
            model="gpt-6.3-astra",
            key_file=str(self.key_path),
            model_context_window=64000,
            verified_context_window=64000,
        )

        self.store = SimpleNamespace(
            reserve=Mock(return_value=1),
            complete_request=Mock(),
        )

        self.provider = Orimise(
            self.cfg, self.store
        )

        self.key_path.write_text(self.NEW)

    def assert_denied(self, content):
        with patch(
            "ai_factory.provider.http.client.HTTPSConnection"
        ) as connect:

            with self.assertRaisesRegex(
                ProviderError, "secret_export_denied"
            ):
                self.provider.send({
                    "model": self.cfg.model,
                    "input": content,
                })

            connect.assert_not_called()

        self.store.reserve.assert_not_called()
        self.store.complete_request.assert_not_called()

    def test_current_key_denied_before_transport(self):
        self.assert_denied(self.NEW)

    def test_previous_key_denied_before_transport(self):
        self.assert_denied(self.OLD)

    def test_embedded_current_key_denied(self):
        self.assert_denied(
            "prefix " + self.NEW + " suffix"
        )

    def test_embedded_previous_key_denied(self):
        self.assert_denied(
            "prefix " + self.OLD + " suffix"
        )

    def test_rotated_key_used_for_authorization(self):
        chunks = iter([
            b'{"status":"completed"}',
            b"",
        ])

        response = SimpleNamespace(
            status=200,
            read1=lambda n: next(chunks),
        )

        connection = Mock()
        connection.getresponse.return_value = response

        with patch(
            "ai_factory.provider.http.client.HTTPSConnection",
            return_value=connection,
        ) as connect:

            self.provider.send({
                "model": self.cfg.model,
                "input": "ordinary offline test",
            })

        self.assertEqual(
            connect.call_args.args[0],
            "api.xpiki.com",
        )

        headers = connection.request.call_args.kwargs[
            "headers"
        ]

        self.assertEqual(
            headers["Authorization"],
            "Bearer " + self.NEW,
        )

        wire = connection.request.call_args.kwargs[
            "body"
        ]

        self.assertNotIn(self.OLD.encode(), wire)
        self.assertNotIn(self.NEW.encode(), wire)

        self.store.reserve.assert_called_once()

    def test_missing_key_denied_before_transport(self):
        self.key_path.unlink()

        with patch(
            "ai_factory.provider.http.client.HTTPSConnection"
        ) as connect:

            with self.assertRaisesRegex(
                ProviderError, "auth"
            ):
                self.provider.send({
                    "model": self.cfg.model,
                    "input": "ordinary offline test",
                })

            connect.assert_not_called()

        self.store.reserve.assert_not_called()


if __name__ == "__main__":
    unittest.main()
