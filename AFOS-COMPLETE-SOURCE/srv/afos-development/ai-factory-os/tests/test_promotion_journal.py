import json
import os
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from ai_factory.workspace import Workspace, inventory
from ai_factory.patch_promotion import (
    digest_inventory,
    promote_verified_patch,
)
from ai_factory.promotion_journal import PromotionJournal


class PromotionJournalTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.root = Path(self.tmp.name)

        self.manager = Workspace(self.root)
        self.workspace = self.manager.path(1)

        (self.workspace / "src").mkdir()

        self.source = self.workspace / "src/value.py"
        self.source.write_text("value = 1\n")

        self.original = inventory(self.workspace)
        self.before = self.manager.checkpoint(1)

        self.candidate = self.root / "candidate"
        self.candidate.mkdir()

        (self.candidate / "src").mkdir()

        (self.candidate / "src/value.py").write_text(
            "value = 2\n"
        )

        self.proposed = inventory(self.candidate)

        self.journal_dir = self.root / "promotion-journal"

        self.journal = PromotionJournal(
            self.manager,
            self.journal_dir,
        )

    def prepare(self):
        self.journal.prepare(
            1,
            path="src/value.py",
            before=self.before,
            after=digest_inventory(self.proposed),
            old_sha256=self.original["src/value.py"],
            new_sha256=self.proposed["src/value.py"],
            mode=0o600,
        )

    def apply(self):
        self.source.write_text("value = 2\n")

    def reopen(self):
        return PromotionJournal(
            Workspace(self.root),
            self.journal_dir,
        )

    def test_no_pending_transaction(self):
        self.assertEqual(
            self.journal.recover(1),
            "no_pending_promotion",
        )

    def test_crash_before_write(self):
        self.prepare()

        self.assertEqual(
            self.reopen().recover(1),
            "original_preserved",
        )

        self.assertEqual(
            inventory(self.workspace), self.original
        )

    def test_crash_after_write_rolls_back(self):
        self.prepare()
        self.apply()

        self.assertEqual(
            self.reopen().recover(1),
            "rolled_back",
        )

        self.assertEqual(
            inventory(self.workspace), self.original
        )

    def test_committed_transaction_preserved(self):
        self.prepare()
        self.apply()
        self.journal.commit(1)

        self.assertEqual(
            self.reopen().recover(1),
            "committed_preserved",
        )

        self.assertEqual(
            inventory(self.workspace), self.proposed
        )

    def test_recovery_idempotent(self):
        self.prepare()
        self.apply()

        self.reopen().recover(1)

        self.assertEqual(
            self.reopen().recover(1),
            "no_pending_promotion",
        )

        self.assertEqual(
            inventory(self.workspace), self.original
        )

    def test_external_mutation_not_overwritten(self):
        self.prepare()
        self.source.write_text("value = 99\n")

        with self.assertRaisesRegex(
            ValueError, "journal_workspace_changed"
        ):
            self.reopen().recover(1)

        self.assertEqual(
            self.source.read_text(),
            "value = 99\n",
        )

        self.assertIsNotNone(self.journal.read(1))

    def test_corrupted_journal_denied(self):
        self.prepare()

        self.journal.path(1).write_text(
            '{"invalid":true}'
        )

        with self.assertRaises(ValueError):
            self.reopen().recover(1)

        self.assertEqual(
            inventory(self.workspace), self.original
        )

    def test_corrupted_backup_denied(self):
        self.prepare()
        self.apply()

        backup = (
            self.manager.snapshots
            / self.before
            / "src/value.py"
        )

        backup.write_text("value = 100\n")

        with self.assertRaises(ValueError):
            self.reopen().recover(1)

        self.assertEqual(
            inventory(self.workspace), self.proposed
        )

    def test_duplicate_pending_transaction_denied(self):
        self.prepare()

        with self.assertRaisesRegex(
            ValueError, "promotion_already_pending"
        ):
            self.prepare()

    def test_unsafe_directory_denied(self):
        self.journal_dir.chmod(0o777)

        with self.assertRaises(ValueError):
            self.reopen()

    def test_integrated_success_committed(self):
        result = promote_verified_patch(
            self.manager,
            1,
            self.candidate,
            expected_inventory=self.original,
            allowed_paths={"src/value.py"},
            expected_tests=1,
            verifier=lambda path: (
                True, "unittest_passed=1"
            ),
            may_continue=lambda: True,
            journal=self.journal,
        )

        self.assertEqual(result["status"], "promoted")

        self.assertEqual(
            self.journal.read(1)["state"],
            "committed",
        )

        self.assertEqual(
            self.reopen().recover(1),
            "committed_preserved",
        )

    def test_integrated_failure_rolls_back(self):
        def verify(path):
            if path == self.workspace:
                return False, "verification_failed"

            return True, "unittest_passed=1"

        with self.assertRaisesRegex(
            ValueError, "promotion_verification_failed"
        ):
            promote_verified_patch(
                self.manager,
                1,
                self.candidate,
                expected_inventory=self.original,
                allowed_paths={"src/value.py"},
                expected_tests=1,
                verifier=verify,
                may_continue=lambda: True,
                journal=self.journal,
            )

        self.assertEqual(
            inventory(self.workspace), self.original
        )

        self.assertIsNone(self.journal.read(1))
