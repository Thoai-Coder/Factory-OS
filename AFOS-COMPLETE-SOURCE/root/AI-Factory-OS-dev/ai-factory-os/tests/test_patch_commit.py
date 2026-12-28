import tempfile
import unittest

from unittest.mock import patch

from ai_factory.store import Store
from ai_factory.workspace import Workspace
from ai_factory.patch_commit import PatchCommit
from ai_factory.patch_promotion import digest_inventory
from ai_factory.workspace import inventory

import hashlib


class PatchCommitTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.store = Store(self.tmp.name)
        self.manager = Workspace(self.store.root)

        self.project = self.store.project(
            "Patch commit",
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
        )

        self.before = self.manager.checkpoint(
            self.project
        )

        proposed = inventory(self.workspace)

        proposed["src/value.py"] = (
            hashlib.sha256(
                b"value = 2\n"
            ).hexdigest()
        )

        self.after = digest_inventory(proposed)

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

        self.commit = PatchCommit(
            self.store, self.manager
        )

    def prepare(self, **overrides):
        options = {
            "task_id": self.task,
            "project_id": self.project,
            "session_id": self.session,
            "before": self.before,
            "after": self.after,
            "expected_tests": 1,
        }

        options.update(overrides)

        return self.commit.prepare(**options)

    def apply(self):
        self.source.write_text("value = 2\n")

        self.assertEqual(
            self.manager.checkpoint(self.project),
            self.after,
        )

    def confirm(self, evidence="unittest_passed=1"):
        return self.commit.confirm(
            self.session,
            evidence=evidence,
        )

    def action(self):
        return self.commit.recovery_action(
            self.session
        )

    def test_prepare(self):
        self.prepare()

        row = self.commit.record(self.session)

        self.assertEqual(row["state"], "prepared")
        self.assertEqual(row["task_id"], self.task)
        self.assertEqual(
            row["before_digest"], self.before
        )

    def test_duplicate_prepare_denied(self):
        self.prepare()

        with self.assertRaisesRegex(
            ValueError, "patch_commit_exists"
        ):
            self.prepare()

    def test_wrong_task_denied(self):
        with self.assertRaisesRegex(
            ValueError, "patch_task_not_eligible"
        ):
            self.prepare(task_id=self.task + 100)

    def test_wrong_session_denied(self):
        with self.assertRaisesRegex(
            ValueError, "patch_session_closed"
        ):
            self.prepare(session_id="nonexistent")

    def test_invalid_digest_denied(self):
        with self.assertRaisesRegex(
            ValueError, "invalid_patch_commit"
        ):
            self.prepare(after="invalid")

    def test_root_denied(self):
        with patch(
            "ai_factory.patch_commit.os.geteuid",
            return_value=0,
        ):
            with self.assertRaisesRegex(
                ValueError,
                "patch_root_execution_denied",
            ):
                self.prepare()

    def test_confirm_updates_checkpoint(self):
        self.prepare()
        self.apply()

        result = self.confirm()

        self.assertEqual(
            result["status"], "committed"
        )

        self.assertEqual(
            self.store.task(self.task)["last_hash"],
            self.after,
        )

        self.assertFalse(result["task_completed"])

    def test_confirm_does_not_finish_task(self):
        self.prepare()
        self.apply()
        self.confirm()

        self.assertEqual(
            self.store.task(self.task)["status"],
            "running",
        )

    def test_wrong_evidence_denied(self):
        self.prepare()
        self.apply()

        with self.assertRaisesRegex(
            ValueError, "patch_evidence_mismatch"
        ):
            self.confirm("unittest_passed=2")

        self.assertEqual(
            self.commit.record(self.session)["state"],
            "prepared",
        )

    def test_unapplied_patch_denied(self):
        self.prepare()

        with self.assertRaises(ValueError):
            self.confirm()

    def test_original_recovery(self):
        self.prepare()

        self.assertEqual(
            self.action(), "preserve_original"
        )

    def test_unconfirmed_patch_requires_rollback(self):
        self.prepare()
        self.apply()

        self.assertEqual(
            self.action(), "rollback_required"
        )

    def test_committed_patch_preserved(self):
        self.prepare()
        self.apply()
        self.confirm()

        self.assertEqual(
            self.action(), "preserve_committed"
        )

    def test_external_mutation_denied(self):
        self.prepare()

        self.source.write_text("value = 99\n")

        with self.assertRaisesRegex(
            ValueError, "patch_workspace_changed"
        ):
            self.action()

    def test_rollback_confirmation_idempotent(self):
        self.prepare()
        self.apply()

        self.source.write_text("value = 1\n")

        self.assertTrue(
            self.commit.mark_rolled_back(
                self.session
            )
        )

        self.assertFalse(
            self.commit.mark_rolled_back(
                self.session
            )
        )

        self.assertEqual(
            self.commit.record(self.session)["state"],
            "rolled_back",
        )

    def test_reopen_preserves_commit_and_ledger(self):
        self.prepare()
        self.apply()

        ledger = self.store.read(
            "SELECT * FROM api_requests"
        )

        self.confirm()

        reopened = Store(self.store.root)

        commit = PatchCommit(
            reopened,
            Workspace(reopened.root),
        )

        self.assertEqual(
            commit.recovery_action(self.session),
            "preserve_committed",
        )

        self.assertEqual(
            reopened.read(
                "SELECT * FROM api_requests"
            ),
            ledger,
        )

        self.assertEqual(
            reopened.task(self.task)["id"],
            self.task,
        )
