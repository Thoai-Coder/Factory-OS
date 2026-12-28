import os
import tempfile
import unittest

from pathlib import Path

from ai_factory.patch_cleanup import (
    cleanup_candidate,
    recover_candidates,
    valid_candidate_name,
)


class CandidateNameTests(unittest.TestCase):

    def setUp(self):
        self.assertNotEqual(os.geteuid(), 0)

        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name)

        self.parent = (
            self.root / "direct-patch-candidates"
        )

        self.parent.mkdir(mode=0o700)

    def candidate(self):
        return Path(tempfile.mkdtemp(
            prefix="patch-candidate-",
            dir=self.parent,
        ))

    def test_generated_name_accepted(self):
        candidate = self.candidate()

        self.assertTrue(
            valid_candidate_name(candidate.name)
        )

    def test_unknown_names_rejected(self):
        for name in (
            "candidate",
            "workspace",
            "checkpoint",
            "patch-candidate-",
            "patch-candidate-123",
            "patch-candidate-123456789",
            "patch-candidate-ABCDEFGH",
            "patch-candidate-1234567!",
            "../patch-candidate-12345678",
        ):
            with self.subTest(name=name):
                self.assertFalse(
                    valid_candidate_name(name)
                )

    def test_valid_candidate_cleanup(self):
        candidate = self.candidate()

        self.assertTrue(
            cleanup_candidate(self.root, candidate)
        )

        self.assertFalse(candidate.exists())

    def test_unknown_private_directory_preserved(self):
        unknown = self.parent / "unknown"
        unknown.mkdir(mode=0o700)

        with self.assertRaisesRegex(RuntimeError, "invalid_candidate_name"):
            cleanup_candidate(self.root, unknown)

        self.assertTrue(unknown.is_dir())

    def test_unknown_entry_prevents_all_deletion(self):
        candidate = self.candidate()

        unknown = self.parent / "unknown"
        unknown.mkdir(mode=0o700)

        with self.assertRaisesRegex(RuntimeError, "invalid_candidate_name"):
            recover_candidates(self.root)

        self.assertTrue(candidate.is_dir())
        self.assertTrue(unknown.is_dir())

    def test_recover_generated_candidates(self):
        first = self.candidate()
        second = self.candidate()

        self.assertEqual(
            recover_candidates(self.root), 2
        )

        self.assertFalse(first.exists())
        self.assertFalse(second.exists())

        self.assertEqual(
            recover_candidates(self.root), 0
        )

    def test_workspace_preserved(self):
        workspace = self.root / "workspace"
        workspace.mkdir(mode=0o700)

        target = workspace / "source.py"
        target.write_text("value = 123")

        candidate = self.candidate()

        self.assertEqual(
            recover_candidates(self.root), 1
        )

        self.assertFalse(candidate.exists())
        self.assertEqual(
            target.read_text(), "value = 123"
        )

    def test_valid_name_symlink_preserved(self):
        candidate = self.candidate()

        outside = self.root / "outside"
        outside.mkdir(mode=0o700)

        link = (
            self.parent
            / "patch-candidate-link0001"
        )

        link.symlink_to(
            outside,
            target_is_directory=True,
        )

        with self.assertRaisesRegex(RuntimeError, "candidate_recovery_unsafe_entry"):
            recover_candidates(self.root)

        self.assertTrue(candidate.exists())
        self.assertTrue(link.is_symlink())
        self.assertTrue(outside.exists())
