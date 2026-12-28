import copy
import os
import tempfile
import unittest

from pathlib import Path

from ai_factory.batch_journal import (
    BatchJournal,
    validate_record,
    MAX_RECORD_BYTES,
)


class BatchJournalTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name)

        self.journal = BatchJournal(
            self.root / "journal"
        )

        self.record = {
            "version": 1,
            "task_id": 7,
            "project_id": 2,
            "session_id": "session-fixture",
            "before": "1" * 64,
            "after": "2" * 64,
            "expected_tests": 10,
            "files": [
                {
                    "path": "src/value.py",
                    "old_sha256": "3" * 64,
                    "new_sha256": "4" * 64,
                    "mode": 0o600,
                },
                {
                    "path": "tests/test_new.py",
                    "old_sha256": "5" * 64,
                    "new_sha256": "6" * 64,
                    "mode": 0o600,
                },
            ],
        }

    def test_prepare_and_read(self):
        self.journal.prepare(self.record)

        self.assertEqual(
            self.journal.read(2),
            self.record,
        )

    def test_reopen_preserves_record(self):
        self.journal.prepare(self.record)

        reopened = BatchJournal(
            self.root / "journal"
        )

        self.assertEqual(
            reopened.read(2), self.record
        )

    def test_private_file_mode(self):
        self.journal.prepare(self.record)

        self.assertEqual(
            self.journal.path(2).stat().st_mode & 0o777,
            0o600,
        )

    def test_missing_record(self):
        self.assertIsNone(
            self.journal.read(2)
        )

    def test_duplicate_prepare_denied(self):
        self.journal.prepare(self.record)

        with self.assertRaises(ValueError):
            self.journal.prepare(self.record)

    def test_invalid_task_id(self):
        self.record["task_id"] = True

        with self.assertRaises(ValueError):
            validate_record(self.record)

    def test_invalid_session_id(self):
        self.record["session_id"] = "../outside"

        with self.assertRaises(ValueError):
            validate_record(self.record)

    def test_invalid_checkpoint(self):
        self.record["after"] = "invalid"

        with self.assertRaises(ValueError):
            validate_record(self.record)

    def test_duplicate_file_denied(self):
        self.record["files"].append(
            copy.deepcopy(self.record["files"][0])
        )

        with self.assertRaises(ValueError):
            validate_record(self.record)

    def test_unauthorized_path_denied(self):
        self.record["files"][0]["path"] = ".env"

        with self.assertRaises(ValueError):
            validate_record(self.record)

    def test_symlink_denied(self):
        target = self.root / "outside"
        target.write_text("{}")

        self.journal.path(2).symlink_to(target)

        with self.assertRaises(OSError):
            self.journal.read(2)

    def test_hardlink_denied(self):
        self.journal.prepare(self.record)

        os.link(
            self.journal.path(2),
            self.root / "second-link",
        )

        with self.assertRaises(ValueError):
            self.journal.read(2)

    def test_public_permissions_denied(self):
        self.journal.prepare(self.record)

        self.journal.path(2).chmod(0o644)

        with self.assertRaises(ValueError):
            self.journal.read(2)

    def test_oversized_record_denied(self):
        self.journal.path(2).write_bytes(
            b"x" * (MAX_RECORD_BYTES + 1)
        )

        with self.assertRaises(ValueError):
            self.journal.read(2)

    def test_clear_requires_matching_record(self):
        self.journal.prepare(self.record)

        wrong = copy.deepcopy(self.record)
        wrong["task_id"] = 99

        with self.assertRaises(ValueError):
            self.journal.clear(
                2, expected_record=wrong
            )

        self.assertEqual(
            self.journal.read(2), self.record
        )

    def test_clear_is_idempotent(self):
        self.journal.prepare(self.record)

        self.assertTrue(
            self.journal.clear(
                2, expected_record=self.record
            )
        )

        self.assertFalse(
            self.journal.clear(
                2, expected_record=self.record
            )
        )

        self.assertIsNone(self.journal.read(2))
