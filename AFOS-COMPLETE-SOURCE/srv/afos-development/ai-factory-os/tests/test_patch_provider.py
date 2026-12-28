import json
import tempfile
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ai_factory.config import Config
from ai_factory.store import Store
from ai_factory.provider import Orimise, ProviderError
from ai_factory.workspace import inventory
from ai_factory.patch_provider import (
    PatchProvider,
    parse_patch_response,
)


class PatchProviderTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        root = Path(self.tmp.name)

        self.store = Store(str(root / "state"))

        self.cfg = Config(
            mode="nghimmo",
            engine="codex",
            base_url="https://api.nghimmo.com/v1",
            model="gpt-6.3-astra",
            key_file="offline-fixture",
            max_requests_per_task=2,
            max_requests_per_day=3,
        )

        project = self.store.project(
            "patch-provider", "Offline fixture"
        )

        self.task = self.store.submit(
            project, "Repair", "Repair value", "work", 3
        )

        self.store.claim()

        self.digest = "a" * 64

        first = self.store.new_session(self.task)

        self.store.session_end(
            self.task,
            first,
            "verification_failed",
            self.digest,
            "verification_failed",
        )

        self.session = self.store.new_session(self.task)

        self.workspace = root / "workspace"
        self.workspace.mkdir()
        (self.workspace / "src").mkdir()

        (self.workspace / "src/value.py").write_text(
            "value = 1\n"
        )

        (self.workspace / "src/unrelated.py").write_text(
            "unrelated = 'PRIVATE_FIXTURE'\n"
        )

        self.baseline = inventory(self.workspace)

        self.provider = Orimise.__new__(Orimise)
        self.provider.cfg = self.cfg
        self.provider.store = self.store
        self.provider.key = "offline-fixture-secret"
        import tempfile as _credential_tempfile
        from pathlib import Path as _CredentialPath
        from dataclasses import replace as _credential_replace
        _credential_dir = _credential_tempfile.TemporaryDirectory()
        self.addCleanup(_credential_dir.cleanup)
        _credential_path = _CredentialPath(_credential_dir.name) / "fixture.key"
        _credential_path.write_text(self.provider.key, encoding='utf-8')
        _credential_path.chmod(0o600)
        self.provider.cfg = _credential_replace(
            self.provider.cfg, key_file=str(_credential_path)
        )

        self.feedback = {
            "version": 1,
            "category": "assertion",
            "tests_run": 1,
            "expected_tests": 1,
            "failures": [
                {"kind": "FAIL", "category": "assertion"}
            ],
            "fingerprint": "b" * 64,
        }

        self.proposal = {
            "path": "src/value.py",
            "before_sha256": self.baseline["src/value.py"],
            "replacement": "value = 2\n",
        }

    def adapter(self, **overrides):
        options = {
            "task_id": self.task,
            "session_id": self.session,
            "checkpoint": self.digest,
            "workspace": self.workspace,
            "expected_inventory": self.baseline,
            "allowed_paths": {"src/value.py"},
            "objective": "Repair value",
            "source_export_authorized": True,
        }

        options.update(overrides)

        return PatchProvider(self.provider, **options)

    def response(self, text=None):
        return {
            "status": "completed",
            "output": [{
                "type": "message",
                "role": "assistant",
                "content": [{
                    "type": "output_text",
                    "text": (
                        json.dumps(self.proposal)
                        if text is None else text
                    ),
                }],
            }],
        }

    def invoke(self, adapter):
        return adapter.propose(
            attempt=1,
            feedback=self.feedback,
            allowed_paths={"src/value.py"},
        )

    def transport(self, response=None, status=200):
        raw = json.dumps(
            response if response is not None
            else self.response()
        ).encode()

        chunks = iter([raw, b""])

        reply = SimpleNamespace(
            status=status,
            read1=lambda size: next(chunks),
            read=lambda size: raw,
        )

        conn = SimpleNamespace(
            request=lambda *args, **kwargs: None,
            getresponse=lambda: reply,
            close=lambda: None,
        )

        return patch(
            "ai_factory.provider.http.client.HTTPSConnection",
            return_value=conn,
        )

    def ledger(self):
        return self.store.read(
            "SELECT * FROM api_requests ORDER BY id"
        )

    def test_valid_response(self):
        self.assertEqual(
            parse_patch_response(self.response()),
            self.proposal,
        )

    def test_duplicate_json_key_denied(self):
        with self.assertRaises(ProviderError):
            parse_patch_response(self.response(
                '{"path":"a","path":"b",'
                '"before_sha256":"x","replacement":"y"}'
            ))

    def test_tool_output_denied(self):
        response = self.response()

        response["output"].append({
            "type": "function_call",
        })

        with self.assertRaises(ProviderError):
            parse_patch_response(response)

    def test_source_export_requires_permission(self):
        with self.assertRaises(ValueError):
            self.adapter(source_export_authorized=False)

    def test_prompt_excludes_unrelated_source_and_key(self):
        prompt = self.adapter().build_prompt(self.feedback)

        self.assertIn("value = 1", prompt)
        self.assertNotIn("PRIVATE_FIXTURE", prompt)
        self.assertNotIn(self.provider.key, prompt)

    def test_real_provider_adapter_reserves_once(self):
        with self.transport() as connect:
            result = self.invoke(self.adapter())

        self.assertEqual(result, self.proposal)
        self.assertEqual(connect.call_count, 1)

        rows = self.ledger()

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["task_id"], self.task)
        self.assertEqual(rows[0]["session_id"], self.session)
        self.assertEqual(rows[0]["purpose"], "direct_patch")
        self.assertEqual(rows[0]["status"], "ok")

    def test_task_budget_blocks_third_request(self):
        for _ in range(2):
            with self.transport():
                self.invoke(self.adapter())

        with self.transport() as connect:
            with self.assertRaises(ProviderError):
                self.invoke(self.adapter())

        self.assertEqual(connect.call_count, 0)
        self.assertEqual(len(self.ledger()), 2)

    def test_provider_error_remains_charged(self):
        with self.transport(status=503):
            with self.assertRaises(ProviderError):
                self.invoke(self.adapter())

        rows = self.ledger()

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "upstream")

    def test_invalid_patch_remains_charged(self):
        self.proposal["path"] = "src/unrelated.py"

        with self.transport():
            with self.assertRaises(ProviderError):
                self.invoke(self.adapter())

        self.assertEqual(len(self.ledger()), 1)
        self.assertEqual(
            inventory(self.workspace), self.baseline
        )

    def test_changed_workspace_denies_request(self):
        (self.workspace / "src/value.py").write_text(
            "value = 9\n"
        )

        with self.transport() as connect:
            with self.assertRaises(ProviderError):
                self.invoke(self.adapter())

        self.assertEqual(connect.call_count, 0)
        self.assertEqual(len(self.ledger()), 0)
