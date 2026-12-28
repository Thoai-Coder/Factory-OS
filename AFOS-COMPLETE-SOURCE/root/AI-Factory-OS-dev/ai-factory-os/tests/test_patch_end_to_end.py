import json
import tempfile
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ai_factory.config import Config
from ai_factory.store import Store
from ai_factory.provider import Orimise
from ai_factory.workspace import Workspace, inventory
from ai_factory.patch_hook import handle_failure
from ai_factory.patch_verifier import IndependentPatchVerifier
from ai_factory.feedback_store import load_feedback


class PatchEndToEndTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(
            prefix="af-patch-e2e-"
        )

        self.addCleanup(self.tmp.cleanup)

        root = Path(self.tmp.name)

        self.store = Store(str(root / "state"))
        # Match the real Controller workspace layout.
        self.manager = Workspace(self.store.root)

        self.cfg = Config(
            mode="nghimmo",
            engine="codex",
            base_url="https://api.nghimmo.com/v1",
            model="gpt-6.3-astra",
            key_file="offline-fixture",
            max_requests_per_task=4,
            max_requests_per_day=8,
            max_sessions=10,
            max_no_progress=4,
        )

        self.project = self.store.project(
            "patch-e2e",
            "Repair value using independent verification",
        )

        self.task = self.store.submit(
            self.project,
            "Repair",
            "Correct value to 2",
            "work",
            3,
        )

        self.store.claim()

        self.workspace = self.manager.path(
            self.project
        )

        (self.workspace / "src").mkdir()
        (self.workspace / "tests").mkdir()

        self.source = self.workspace / "src/value.py"

        self.source.write_text("value = 1\n")

        self.test = (
            self.workspace / "tests/test_value.py"
        )

        self.test.write_text(
            "import unittest\n"
            "from src.value import value\n"
            "class ValueTests(unittest.TestCase):\n"
            "    def test_value(self):\n"
            "        self.assertEqual(value, 2)\n"
        )

        self.baseline = inventory(self.workspace)

        self.original_tests = {
            name: digest
            for name, digest in self.baseline.items()
            if name.startswith("tests/")
        }

        self.checkpoint = self.manager.checkpoint(
            self.project
        )

        self.policy = {
            "expected_tests": 1,
            "allowed_paths": {"src/value.py"},
        }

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

        self.controller = Mock()
        self.controller.store = self.store
        self.controller.cfg = self.cfg
        self.controller.workspace = self.manager
        self.controller.runner.provider = self.provider
        self.controller.stopping = False

        self.controller._acceptance_scope_valid.side_effect = (
            self.valid_scope
        )

        with self.store.tx() as conn:
            self.store.put(
                conn, "direct_patch_enabled", "1"
            )

            self.store.put(
                conn,
                "direct_patch_export:" + str(self.task),
                "1",
            )

        verifier = IndependentPatchVerifier(
            expected_tests=1,
            may_continue=lambda: True,
        )

        ok, evidence = verifier(self.workspace)

        self.assertFalse(ok)
        self.assertEqual(
            evidence, "verification_failed"
        )

        session = self.store.new_session(self.task)

        self.store.session_end(
            self.task,
            session,
            "verification_failed",
            self.checkpoint,
            evidence,
            feedback=verifier.last_feedback,
        )

        self.assertIsNotNone(
            load_feedback(
                self.store,
                self.task,
                self.checkpoint,
            )
        )

        self.requests = []

    def valid_scope(self, policy, current):
        if set(current) != set(self.baseline):
            return False

        changed = {
            name
            for name in current
            if current[name] != self.baseline[name]
        }

        return changed <= policy["allowed_paths"]

    def response(self, replacement):
        proposal = {
            "path": "src/value.py",
            "before_sha256": (
                self.baseline["src/value.py"]
            ),
            "replacement": replacement,
        }

        return {
            "status": "completed",
            "output": [{
                "type": "message",
                "role": "assistant",
                "content": [{
                    "type": "output_text",
                    "text": json.dumps(proposal),
                }],
            }],
        }

    def transport(
        self,
        replacement="value = 2\n",
        status=200,
    ):
        raw = json.dumps(
            self.response(replacement)
        ).encode()

        chunks = iter([raw, b""])

        def request(*args, **kwargs):
            self.requests.append(1)

        reply = SimpleNamespace(
            status=status,
            read1=lambda size: next(chunks),
            read=lambda size: raw,
        )

        conn = SimpleNamespace(
            request=request,
            getresponse=lambda: reply,
            close=lambda: None,
        )

        return patch(
            "ai_factory.provider.http.client.HTTPSConnection",
            return_value=conn,
        )

    def handle(self):
        return handle_failure(
            self.controller,
            self.store.task(self.task),
            self.policy,
            self.workspace,
            self.original_tests,
        )

    def ledger(self):
        return self.store.read(
            "SELECT * FROM api_requests ORDER BY id"
        )

    def assert_original(self):
        self.assertEqual(
            inventory(self.workspace),
            self.baseline,
        )

    def test_complete_repair(self):
        with self.transport():
            self.assertTrue(self.handle())

        self.assertEqual(
            self.store.task(self.task)["status"],
            "succeeded",
        )

        self.assertEqual(
            self.source.read_text(),
            "value = 2\n",
        )

        self.assertEqual(len(self.requests), 1)
        self.assertEqual(len(self.ledger()), 1)

        self.assertEqual(
            self.ledger()[0]["purpose"],
            "direct_patch",
        )

    def test_failed_patch_preserves_source(self):
        with self.transport("value = 3\n"):
            self.assertTrue(self.handle())

        self.assert_original()

        self.assertEqual(
            self.store.task(self.task)["status"],
            "blocked",
        )

        self.assertEqual(len(self.requests), 1)
        self.assertEqual(len(self.ledger()), 1)

    def test_provider_failure_preserves_source(self):
        with self.transport(status=503):
            self.assertTrue(self.handle())

        self.assert_original()

        self.assertEqual(len(self.requests), 1)
        self.assertEqual(len(self.ledger()), 1)

        self.assertNotEqual(
            self.store.task(self.task)["status"],
            "succeeded",
        )

    def test_disabled_route_never_requests(self):
        with self.store.tx() as conn:
            self.store.put(
                conn, "direct_patch_enabled", "0"
            )

        with self.transport() as transport:
            self.assertFalse(self.handle())
            transport.assert_not_called()

        self.assert_original()
        self.assertEqual(self.ledger(), [])

    def test_success_preserves_protected_tests(self):
        with self.transport():
            self.assertTrue(self.handle())

        current = inventory(self.workspace)

        for name, digest in self.original_tests.items():
            self.assertEqual(current[name], digest)

        self.assertEqual(
            set(current), set(self.baseline)
        )

        self.assertEqual(
            self.store.task(self.task)["status"],
            "succeeded",
        )

    def test_success_has_durable_commit(self):
        with self.transport():
            self.assertTrue(self.handle())

        reopened = Store(self.store.root)

        task = reopened.task(self.task)

        self.assertEqual(task["status"], "succeeded")

        rows = reopened.read(
            "SELECT * FROM patch_commits "
            "WHERE task_id=?",
            (self.task,),
        )

        self.assertEqual(len(rows), 1)
        self.assertEqual(
            rows[0]["state"], "committed"
        )

        self.assertEqual(
            rows[0]["after_digest"],
            task["last_hash"],
        )

        sessions = reopened.read(
            "SELECT ended FROM sessions "
            "WHERE task_id=?",
            (self.task,),
        )

        self.assertTrue(sessions)

        self.assertTrue(
            all(row["ended"] is not None
                for row in sessions)
        )


    def assert_candidates_empty(self):
        parent = (
            Path(self.store.root)
            / "direct-patch-candidates"
        )

        if parent.exists():
            self.assertEqual(list(parent.iterdir()), [])

    def test_raw_objective_secret_denied(self):
        with self.store.tx() as conn:
            conn.execute(
                "UPDATE tasks SET objective=? WHERE id=?",
                (
                    'password = "offline-test-secret-value"',
                    self.task,
                ),
            )

        with self.transport() as transport:
            self.assertTrue(self.handle())
            transport.assert_not_called()

        self.assert_original()
        self.assertEqual(self.ledger(), [])
        self.assert_candidates_empty()

        self.assertNotEqual(
            self.store.task(self.task)["status"],
            "succeeded",
        )

    def test_precommit_scope_denial(self):
        self.controller._acceptance_scope_valid.side_effect = (
            lambda policy, current:
                current == self.baseline
        )

        with self.transport():
            self.assertTrue(self.handle())

        self.assert_original()
        self.assert_candidates_empty()
        self.assertEqual(len(self.ledger()), 1)

        self.assertNotEqual(
            self.store.task(self.task)["status"],
            "succeeded",
        )

        tables = self.store.read(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name='patch_commits'"
        )

        if tables:
            self.assertEqual(
                self.store.read(
                    "SELECT * FROM patch_commits "
                    "WHERE state='committed'"
                ),
                [],
            )

    def test_success_cleans_candidate(self):
        with self.transport():
            self.assertTrue(self.handle())

        self.assertEqual(
            self.store.task(self.task)["status"],
            "succeeded",
        )

        self.assert_candidates_empty()
        self.assertEqual(len(self.ledger()), 1)

    def test_rejected_patch_cleans_candidate(self):
        with self.transport("value = 3\\n"):
            self.assertTrue(self.handle())

        self.assert_original()
        self.assert_candidates_empty()
        self.assertEqual(len(self.ledger()), 1)
