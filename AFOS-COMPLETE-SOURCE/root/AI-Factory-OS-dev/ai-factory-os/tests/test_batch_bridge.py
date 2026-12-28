import copy
import stat
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from ai_factory.store import Store
from ai_factory.workspace import (
    Workspace,
    inventory,
    copy_tree,
)
from ai_factory.controller import worker_lock
from ai_factory.patch_scope import build_repair_scope
from ai_factory.patch_promotion import (
    digest_inventory,
    atomic_write,
)
from ai_factory.patch_verifier import IndependentPatchVerifier
from ai_factory.batch_bridge import BatchBridge


class BatchBridgeTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory(
            prefix="af-batch-e2e-"
        )

        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name)

        self.store = Store(
            str(self.root / "state")
        )

        self.manager = Workspace(
            self.store.root
        )

        self.project = self.store.project(
            "batch-e2e",
            "Verify multi-file transaction",
        )

        self.task = self.store.submit(
            self.project,
            "Repair",
            "Correct both values",
            "work",
            3,
        )

        self.store.claim()

        self.work = self.manager.path(
            self.project
        )

        (self.work / "src").mkdir()
        (self.work / "tests").mkdir()

        self.a = "src/a.py"
        self.b = "src/b.py"
        self.test = "tests/test_values.py"

        (self.work / self.a).write_text(
            "a = 1\n"
        )

        (self.work / self.b).write_text(
            "b = 1\n"
        )

        (self.work / self.test).write_text(
            "import unittest\n"
            "from src.a import a\n"
            "from src.b import b\n"
            "class ValueTests(unittest.TestCase):\n"
            "    def test_values(self):\n"
            "        self.assertEqual((a,b),(2,2))\n"
        )

        self.before = inventory(self.work)

        self.before_digest = (
            self.manager.checkpoint(self.project)
        )

        self.scope = build_repair_scope(
            trusted_baseline=self.before,
            current_inventory=self.before,
            protected_tests={
                self.test: self.before[self.test]
            },
            allowed_paths={self.a, self.b},
        )

        verifier = IndependentPatchVerifier(
            expected_tests=1,
            may_continue=lambda: True,
        )

        ok, evidence = verifier(self.work)

        self.assertFalse(ok)
        self.assertEqual(
            evidence, "verification_failed"
        )

        session = self.store.new_session(
            self.task
        )

        self.store.session_end(
            self.task,
            session,
            "verification_failed",
            self.before_digest,
            evidence,
            feedback=verifier.last_feedback,
        )

        self.session = self.store.new_session(
            self.task
        )

        self.assertTrue(self.session)

        self.candidate = self.root / "candidate"
        self.candidate.mkdir(mode=0o700)

        copy_tree(
            self.work,
            self.candidate,
        )

        (self.candidate / self.a).write_text(
            "a = 2\n"
        )

        (self.candidate / self.b).write_text(
            "b = 2\n"
        )

        self.after = inventory(
            self.candidate
        )

        self.record = {
            "version": 1,
            "task_id": self.task,
            "project_id": self.project,
            "session_id": self.session,
            "before": self.before_digest,
            "after": digest_inventory(self.after),
            "expected_tests": 1,
            "files": [
                {
                    "path": path,
                    "old_sha256": self.before[path],
                    "new_sha256": self.after[path],
                    "mode": stat.S_IMODE(
                        (self.work / path).stat().st_mode
                    ),
                }
                for path in (self.a, self.b)
            ],
        }

        self.bridge = BatchBridge(
            self.store,
            self.manager,
        )

    def ledger(self):
        with self.store.tx() as conn:
            return [
                tuple(row)
                for row in conn.execute(
                    "SELECT * FROM api_requests "
                    "ORDER BY id"
                )
            ]

    def promote(self, may_continue=None):
        with worker_lock(self.store.root):
            return self.bridge.promote(
                self.record,
                self.candidate,
                scope=self.scope,
                may_continue=may_continue or (
                    lambda: self.store.may_continue(
                        self.task
                    )
                ),
            )

    def state(self):
        return self.bridge.commits.binding(
            self.record,
            scope=self.scope,
        )["state"]

    def test_real_store_commit(self):
        result = self.promote()

        self.assertEqual(
            result["status"], "committed"
        )

        self.assertEqual(
            self.state(), "committed"
        )

        self.assertEqual(
            inventory(self.work), self.after
        )

        self.assertEqual(
            self.store.task(self.task)["last_hash"],
            self.record["after"],
        )

        self.assertEqual(self.ledger(), [])

    def test_real_verifier_after_commit(self):
        self.promote()

        verifier = IndependentPatchVerifier(
            expected_tests=1,
            may_continue=lambda: True,
        )

        self.assertEqual(
            verifier(self.work),
            (True, "unittest_passed=1"),
        )

    def test_task_not_completed(self):
        result = self.promote()

        self.assertFalse(
            result["task_completed"]
        )

        self.assertEqual(
            self.store.task(self.task)["status"],
            "running",
        )

    def test_original_tests_preserved(self):
        self.promote()

        self.assertEqual(
            inventory(self.work)[self.test],
            self.before[self.test],
        )

    def test_journal_cleared_after_commit(self):
        self.promote()

        self.assertIsNone(
            self.bridge.journal.read(
                self.project
            )
        )

    def test_candidate_mutation_denied(self):
        (self.candidate / self.a).write_text(
            "a = 999\n"
        )

        with self.assertRaises(ValueError):
            self.promote()

        self.assertEqual(
            inventory(self.work), self.before
        )

    def test_candidate_verification_failure(self):
        (self.candidate / self.b).write_text(
            "b = 999\n"
        )

        changed = inventory(self.candidate)

        self.record["after"] = digest_inventory(
            changed
        )

        self.record["files"][1]["new_sha256"] = (
            changed[self.b]
        )

        with self.assertRaisesRegex(
            ValueError,
            "batch_candidate_verification_failed",
        ):
            self.promote()

        self.assertEqual(
            inventory(self.work), self.before
        )

        self.assertEqual(self.ledger(), [])

    def test_partial_write_rollback(self):
        writes = []

        def interrupted(target, data, mode):
            if writes:
                raise RuntimeError(
                    "fixture_interruption"
                )

            atomic_write(target, data, mode)
            writes.append(str(target))

        with patch(
            "ai_factory.batch_bridge.atomic_write",
            side_effect=interrupted,
        ):
            with self.assertRaises(RuntimeError):
                self.promote()

        self.assertEqual(
            inventory(self.work), self.before
        )

        self.assertEqual(
            self.state(), "rolled_back"
        )

        self.assertIsNone(
            self.bridge.journal.read(
                self.project
            )
        )

        self.assertEqual(self.ledger(), [])

    def test_operator_stop_denied(self):
        with self.assertRaises(ValueError):
            self.promote(
                may_continue=lambda: False
            )

        self.assertEqual(
            inventory(self.work), self.before
        )

    def test_commit_survives_store_reopen(self):
        self.promote()

        reopened = Store(
            str(self.store.root)
        )

        bridge = BatchBridge(
            reopened,
            Workspace(reopened.root),
        )

        self.assertEqual(
            bridge.commits.binding(
                self.record,
                scope=self.scope,
            )["state"],
            "committed",
        )

    def test_sqlite_integrity(self):
        self.promote()

        with self.store.tx() as conn:
            result = conn.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0]

        self.assertEqual(result, "ok")

    def test_duplicate_promotion_denied(self):
        self.promote()

        with self.assertRaises(ValueError):
            self.promote()

        self.assertEqual(
            inventory(self.work), self.after
        )

        self.assertEqual(self.ledger(), [])
