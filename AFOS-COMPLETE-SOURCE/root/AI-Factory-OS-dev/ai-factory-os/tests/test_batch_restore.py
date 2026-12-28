import copy
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from ai_factory.batch_restore import restore_batch
from ai_factory.batch_journal import BatchJournal
from ai_factory.patch_scope import build_repair_scope
from ai_factory.patch_promotion import digest_inventory, atomic_write
from ai_factory.workspace import Workspace, inventory


class BatchRestoreTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name)
        self.manager = Workspace(self.root)
        self.work = self.manager.path(1)

        (self.work / "src").mkdir()
        (self.work / "tests").mkdir()

        self.a = "src/a.py"
        self.b = "src/b.py"
        self.c = "src/c.py"
        self.test = "tests/test_original.py"

        self.old = {
            self.a: b"a = 1\n",
            self.b: b"b = 1\n",
            self.c: b"c = 1\n",
            self.test: b"assert True\n",
        }

        self.new = {
            self.a: b"a = 2\n",
            self.b: b"b = 2\n",
        }

        for path, data in self.old.items():
            (self.work / path).write_bytes(data)
            (self.work / path).chmod(0o600)

        self.before = inventory(self.work)
        self.before_digest = self.manager.checkpoint(1)

        self.scope = build_repair_scope(
            trusted_baseline=self.before,
            current_inventory=self.before,
            protected_tests={
                self.test: self.before[self.test]
            },
            allowed_paths={self.a, self.b},
        )

        self.apply(self.a, self.b)

        self.after = inventory(self.work)
        self.after_digest = self.manager.checkpoint(1)

        self.record = {
            "version": 1,
            "task_id": 1,
            "project_id": 1,
            "session_id": "fixture-session",
            "before": self.before_digest,
            "after": self.after_digest,
            "expected_tests": 1,
            "files": [
                {
                    "path": path,
                    "old_sha256": self.before[path],
                    "new_sha256": self.after[path],
                    "mode": 0o600,
                }
                for path in (self.a, self.b)
            ],
        }

        for path, data in self.old.items():
            (self.work / path).write_bytes(data)

        self.journal = BatchJournal(
            self.root / "batch-journal"
        )

        self.journal.prepare(self.record)

    def apply(self, *paths):
        for path in paths:
            (self.work / path).write_bytes(
                self.new[path]
            )

    def restore(self, state="prepared", record=None):
        return restore_batch(
            self.manager,
            record if record is not None else self.record,
            scope=self.scope,
            sqlite_state=state,
        )

    def test_original_preserved(self):
        result = self.restore()

        self.assertEqual(
            result["status"], "original_preserved"
        )

    def test_partial_rollback(self):
        self.apply(self.a)

        result = self.restore()

        self.assertEqual(
            result["restored_paths"], [self.a]
        )

        self.assertEqual(
            inventory(self.work), self.before
        )

    def test_full_rollback(self):
        self.apply(self.a, self.b)

        result = self.restore()

        self.assertEqual(
            result["status"], "rolled_back"
        )

        self.assertEqual(
            inventory(self.work), self.before
        )

    def test_rollback_idempotent(self):
        self.apply(self.a, self.b)

        self.restore()

        self.assertEqual(
            self.restore()["status"],
            "original_preserved",
        )

    def test_committed_preserved(self):
        self.apply(self.a, self.b)

        result = self.restore("committed")

        self.assertEqual(
            result["status"], "committed_preserved"
        )

        self.assertEqual(
            inventory(self.work), self.after
        )

    def test_committed_partial_denied(self):
        self.apply(self.a)

        current = inventory(self.work)

        with self.assertRaises(ValueError):
            self.restore("committed")

        self.assertEqual(
            inventory(self.work), current
        )

    def test_unknown_version_denied(self):
        self.apply(self.a)

        (self.work / self.b).write_text("b = 999\n")

        current = inventory(self.work)

        with self.assertRaises(ValueError):
            self.restore()

        self.assertEqual(
            inventory(self.work), current
        )

    def test_protected_test_denied(self):
        self.apply(self.a)

        (self.work / self.test).write_text("pass\n")

        current = inventory(self.work)

        with self.assertRaises(ValueError):
            self.restore()

        self.assertEqual(
            inventory(self.work), current
        )

    def test_corrupt_snapshot_denied(self):
        self.apply(self.a)

        snapshot = (
            self.manager.snapshots / self.before_digest
        )

        (snapshot / self.a).write_text("a = 999\n")

        current = inventory(self.work)

        with self.assertRaises(ValueError):
            self.restore()

        self.assertEqual(
            inventory(self.work), current
        )

    def test_invalid_after_digest_denied(self):
        self.apply(self.a)

        record = copy.deepcopy(self.record)
        record["after"] = "f" * 64

        current = inventory(self.work)

        with self.assertRaises(ValueError):
            self.restore(record=record)

        self.assertEqual(
            inventory(self.work), current
        )

    def test_file_mode_restored(self):
        self.apply(self.a)

        (self.work / self.a).chmod(0o644)

        self.restore()

        self.assertEqual(
            (self.work / self.a).stat().st_mode & 0o777,
            0o600,
        )

    def test_interrupted_rollback_can_resume(self):
        self.apply(self.a, self.b)

        writes = []

        def interrupted(target, data, mode):
            if writes:
                raise RuntimeError("fixture_interruption")

            atomic_write(target, data, mode)
            writes.append(str(target))

        with patch(
            "ai_factory.batch_restore.atomic_write",
            side_effect=interrupted,
        ):
            with self.assertRaises(RuntimeError):
                self.restore()

        self.assertEqual(
            inventory(self.work)[self.a],
            self.before[self.a],
        )

        self.assertEqual(
            inventory(self.work)[self.b],
            self.after[self.b],
        )

        result = self.restore()

        self.assertEqual(
            result["restored_paths"], [self.b]
        )

        self.assertEqual(
            inventory(self.work), self.before
        )

    def test_journal_retained_after_rollback(self):
        self.apply(self.a)

        self.restore()

        self.assertEqual(
            self.journal.read(1),
            self.record,
        )

    def test_rolled_back_state_cannot_modify_files(self):
        self.apply(self.a)

        current = inventory(self.work)

        with self.assertRaises(ValueError):
            self.restore("rolled_back")

        self.assertEqual(
            inventory(self.work), current
        )
