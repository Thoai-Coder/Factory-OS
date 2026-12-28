import hashlib
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from ai_factory.store import Store
from ai_factory.workspace import (
    Workspace,
    inventory,
)
from ai_factory.patch_promotion import (
    digest_inventory,
)
from ai_factory.patch_verifier import (
    IndependentPatchVerifier,
)
from ai_factory.patch_transaction_bridge import (
    PatchTransactionBridge,
)


class PatchTransactionBridgeTests(
    unittest.TestCase
):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.store = Store(self.tmp.name)
        self.manager = Workspace(self.store.root)

        self.project = self.store.project(
            "Managed patch",
            "Offline fixture",
        )

        self.task = self.store.submit(
            self.project,
            "Repair",
            "Repair source",
            "work",
            5,
        )

        self.store.claim()

        self.workspace = self.manager.path(
            self.project
        )

        (self.workspace / "src").mkdir()
        (self.workspace / "tests").mkdir()

        self.source = (
            self.workspace / "src/value.py"
        )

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

        self.baseline = inventory(
            self.workspace
        )

        self.before = self.manager.checkpoint(
            self.project
        )

        self.proposed = dict(self.baseline)

        self.proposed["src/value.py"] = (
            hashlib.sha256(
                b"value = 2\n"
            ).hexdigest()
        )

        self.after = digest_inventory(
            self.proposed
        )

        previous = self.store.new_session(
            self.task
        )

        self.store.session_end(
            self.task,
            previous,
            "verification_failed",
            self.before,
            "verification_failed",
        )

        self.session = self.store.new_session(
            self.task
        )

        self.candidate = (
            Path(self.tmp.name) / "candidate"
        )

        self.candidate.mkdir()

        (self.candidate / "src").mkdir()
        (self.candidate / "tests").mkdir()

        (self.candidate / "src/value.py").write_text(
            "value = 2\n"
        )

        (
            self.candidate
            / "tests/test_value.py"
        ).write_bytes(
            self.test.read_bytes()
        )

        self.bridge = PatchTransactionBridge(
            self.store,
            self.manager,
        )

    def prepare(self):
        self.bridge.prepare(
            task_id=self.task,
            project_id=self.project,
            session_id=self.session,
            expected_tests=1,
            path="src/value.py",
            before=self.before,
            after=self.after,
            old_sha256=(
                self.baseline["src/value.py"]
            ),
            new_sha256=(
                self.proposed["src/value.py"]
            ),
            mode=0o600,
        )

    def apply(self):
        self.source.write_text("value = 2\n")

        self.assertEqual(
            self.manager.checkpoint(
                self.project
            ),
            self.after,
        )

    def reopen(self):
        store = Store(self.store.root)

        return PatchTransactionBridge(
            store,
            Workspace(store.root),
        )

    def recover(self):
        return self.reopen().recover_project(
            self.project
        )

    def promote(self, **overrides):
        verifier = IndependentPatchVerifier(
            expected_tests=1,
            may_continue=lambda: True,
            timeout=30,
        )

        options = {
            "task_id": self.task,
            "project_id": self.project,
            "session_id": self.session,
            "candidate": self.candidate,
            "expected_inventory": self.baseline,
            "allowed_paths": {"src/value.py"},
            "expected_tests": 1,
            "verifier": verifier,
            "may_continue": lambda: True,
        }

        options.update(overrides)

        return self.bridge.promote(**options)

    def test_real_verified_promotion(self):
        result = self.promote()

        self.assertTrue(
            result["sqlite_committed"]
        )

        self.assertFalse(
            result["task_completed"]
        )

        self.assertEqual(
            inventory(self.workspace),
            self.proposed,
        )

        self.assertEqual(
            self.store.task(self.task)["last_hash"],
            self.after,
        )

        self.assertIsNone(
            self.bridge.journal.read(
                self.project
            )
        )

    def test_before_write_recovery(self):
        self.prepare()

        self.assertEqual(
            self.recover(),
            "original_preserved",
        )

        self.assertEqual(
            inventory(self.workspace),
            self.baseline,
        )

    def test_after_write_recovery(self):
        self.prepare()
        self.apply()

        self.assertEqual(
            self.recover(),
            "rolled_back",
        )

        self.assertEqual(
            inventory(self.workspace),
            self.baseline,
        )

        self.assertEqual(
            self.bridge.commits.record(
                self.session
            )["state"],
            "rolled_back",
        )

    def test_after_sqlite_commit_recovery(self):
        self.prepare()
        self.apply()

        self.bridge.commits.confirm(
            self.session,
            evidence="unittest_passed=1",
        )

        self.assertEqual(
            self.recover(),
            "committed_preserved",
        )

        self.assertEqual(
            inventory(self.workspace),
            self.proposed,
        )

    def test_recovery_idempotent(self):
        self.prepare()
        self.apply()

        self.recover()

        self.assertEqual(
            self.recover(),
            "no_pending_promotion",
        )

    def test_external_mutation_denied(self):
        self.prepare()

        self.source.write_text(
            "value = 99\n"
        )

        with self.assertRaises(ValueError):
            self.recover()

        self.assertEqual(
            self.source.read_text(),
            "value = 99\n",
        )

    def test_missing_journal_original_preserved(self):
        self.bridge.commits.prepare(
            task_id=self.task,
            project_id=self.project,
            session_id=self.session,
            before=self.before,
            after=self.after,
            expected_tests=1,
        )

        self.assertEqual(
            self.recover(),
            "original_preserved",
        )

    def test_missing_journal_changed_source_denied(self):
        self.bridge.commits.prepare(
            task_id=self.task,
            project_id=self.project,
            session_id=self.session,
            before=self.before,
            after=self.after,
            expected_tests=1,
        )

        self.apply()

        with self.assertRaisesRegex(
            ValueError,
            "managed_journal_missing",
        ):
            self.recover()

    def test_orphan_journal_denied(self):
        orphan = (
            self.bridge.directory
            / "999999.json"
        )

        orphan.write_text("{}")

        with self.assertRaisesRegex(
            ValueError,
            "unknown_managed_journal",
        ):
            self.bridge.recover_all()

    def test_failed_post_verification_rolls_back(self):
        def verify(path):
            if path == self.workspace:
                return (
                    False,
                    "verification_failed",
                )

            return True, "unittest_passed=1"

        with self.assertRaises(ValueError):
            self.promote(verifier=verify)

        self.assertEqual(
            inventory(self.workspace),
            self.baseline,
        )

        self.assertEqual(
            self.bridge.commits.record(
                self.session
            )["state"],
            "rolled_back",
        )

    def test_sqlite_confirmation_failure_rolls_back(self):
        with patch.object(
            self.bridge.commits,
            "confirm",
            side_effect=ValueError(
                "simulated_commit_failure"
            ),
        ):
            with self.assertRaises(ValueError):
                self.promote()

        self.assertEqual(
            inventory(self.workspace),
            self.baseline,
        )

    def test_task_and_api_history_preserved(self):
        ledger = self.store.read(
            "SELECT * FROM api_requests"
        )

        self.promote()

        task = self.store.task(self.task)

        self.assertEqual(
            task["id"], self.task
        )

        self.assertEqual(
            task["status"], "running"
        )

        self.assertEqual(
            task["attempts"], 1
        )

        self.assertEqual(
            self.store.read(
                "SELECT * FROM api_requests"
            ),
            ledger,
        )
