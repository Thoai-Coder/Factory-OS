"""Offline provider configuration and request tests. No network calls."""
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
import json
import tempfile
import unittest
from unittest.mock import patch

from ai_factory.config import Config
from ai_factory.provider import Orimise
from ai_factory.runner import CodexRunner


def config(**extra):
    values = dict(mode="xpiki", engine="codex", base_url="https://api.xpiki.com/v1",
                  model="gpt-6.3-astra", key_file="/unread/fixture",
                  model_context_window=64000, verified_context_window=64000)
    values.update(extra)
    return Config(**values)


class XpikiTests(unittest.TestCase):
    def test_context_and_endpoint_are_required(self):
        for change in (dict(verified_context_window=0), dict(verified_context_window=32000),
                       dict(verified_context_window=True), dict(base_url="https://api.orimise.com/v1"),
                       dict(model="other"), dict(key_file="")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                config(**change)
        with self.assertRaisesRegex(ValueError, "xpiki_context_not_verified"):
            Config.load("deploy/staging.xpiki.example.toml")
        self.assertEqual(config(verified_context_window=400000).model_context_window, 64000)

    def test_controller_requests_high_reasoning(self):
        provider = Orimise.__new__(Orimise)
        provider.cfg = config()
        with patch.object(provider, "send", return_value={"output": [{"type": "message",
                "content": [{"type": "output_text", "text": "{}"}]}]}) as send:
            self.assertEqual(provider.decide("fixture"), {})
        self.assertEqual(send.call_args.args[0]["reasoning"], {"effort": "high"})

    def test_request_host_is_isolated(self):
        provider = Orimise.__new__(Orimise)
        provider.cfg = config()
        provider.key = "synthetic-xpiki-credential-84921"
        import tempfile as _credential_tempfile
        from pathlib import Path as _CredentialPath
        from dataclasses import replace as _credential_replace
        _credential_dir = _credential_tempfile.TemporaryDirectory()
        self.addCleanup(_credential_dir.cleanup)
        _credential_path = _CredentialPath(_credential_dir.name) / "fixture.key"
        _credential_path.write_text(provider.key, encoding='utf-8')
        _credential_path.chmod(0o600)
        provider.cfg = _credential_replace(
            provider.cfg, key_file=str(_credential_path)
        )
        provider.store = SimpleNamespace(reserve=lambda *args: 1, complete_request=lambda *args: None)
        response = SimpleNamespace(status=200, read1=iter([json.dumps({"status": "completed"}).encode(), b""]).__next__)
        response.read1 = lambda n, get=response.read1: get()
        connection = SimpleNamespace(request=lambda *args, **kwargs: None, getresponse=lambda: response, close=lambda: None)
        with patch("ai_factory.provider.http.client.HTTPSConnection", return_value=connection) as connect:
            provider.send({"model": provider.cfg.model, "input": "fixture"})
        self.assertEqual(connect.call_args.args[0], "api.xpiki.com")

    def test_native_codex_receives_high_reasoning(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            binary = root / "codex"
            binary.write_bytes(b"\x7fELFfixture")
            runner = CodexRunner(config(codex_binary=str(binary)), SimpleNamespace(root=root), None)
            @contextmanager
            def gateway(*args):
                yield root, object()
            with patch("ai_factory.runner.serve", gateway), patch("ai_factory.runner.sandbox_args", return_value=[]), \
                    patch.object(runner, "_run") as run:
                runner.execute({"id": 1}, 1, root, "fixture")
            self.assertIn('model_reasoning_effort="high"', run.call_args.args[0])
