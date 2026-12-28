import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_factory.patch_cleanup import cleanup_candidate


class PatchCleanupTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.root = Path(self.tmp.name).resolve()

        self.parent = (
            self.root / "direct-patch-candidates"
        )
        self.parent.mkdir(mode=0o700)

        self.candidate = self.parent / 'patch-candidate-aaaa0001'
        self.candidate.mkdir(mode=0o700)

        (self.candidate / "value.py").write_text(
            "value = 1\n"
        )

    def test_owned_candidate_removed(self):
        self.assertTrue(
            cleanup_candidate(
                self.root, self.candidate
            )
        )
        self.assertFalse(self.candidate.exists())

    def test_cleanup_idempotent(self):
        cleanup_candidate(
            self.root, self.candidate
        )
        self.assertFalse(
            cleanup_candidate(
                self.root, self.candidate
            )
        )

    def test_outside_directory_denied(self):
        outside = self.root / 'patch-candidate-00004801'
        outside.mkdir(mode=0o700)

        with self.assertRaises(RuntimeError):
            cleanup_candidate(self.root, outside)

        self.assertTrue(outside.exists())

    def test_parent_directory_denied(self):
        with self.assertRaises(RuntimeError):
            cleanup_candidate(
                self.root, self.parent
            )

        self.assertTrue(self.parent.exists())

    def test_candidate_symlink_denied(self):
        link = self.parent / 'patch-candidate-00006501'
        link.symlink_to(
            self.candidate,
            target_is_directory=True,
        )

        with self.assertRaises(RuntimeError):
            cleanup_candidate(self.root, link)

        self.assertTrue(self.candidate.exists())

    def test_insecure_permissions_denied(self):
        self.candidate.chmod(0o755)

        with self.assertRaises(RuntimeError):
            cleanup_candidate(
                self.root, self.candidate
            )

        self.assertTrue(self.candidate.exists())

    def test_root_denied(self):
        with patch(
            "ai_factory.patch_cleanup.os.geteuid",
            return_value=0,
        ):
            with self.assertRaises(RuntimeError):
                cleanup_candidate(
                    self.root, self.candidate
                )

        self.assertTrue(self.candidate.exists())

    def test_nested_symlink_preserves_target(self):
        outside = self.root / "protected.txt"
        outside.write_text("protected")

        (self.candidate / "link").symlink_to(
            outside
        )

        cleanup_candidate(
            self.root, self.candidate
        )

        self.assertEqual(
            outside.read_text(), "protected"
        )


    def test_recover_multiple_candidates(self):
        from ai_factory.patch_cleanup import recover_candidates

        second = self.parent / 'patch-candidate-aaaa0002'
        second.mkdir(mode=0o700)

        self.assertEqual(recover_candidates(self.root), 2)
        self.assertEqual(list(self.parent.iterdir()), [])

    def test_recovery_is_idempotent(self):
        from ai_factory.patch_cleanup import recover_candidates

        self.assertEqual(recover_candidates(self.root), 1)
        self.assertEqual(recover_candidates(self.root), 0)

    def test_recovery_missing_parent(self):
        from ai_factory.patch_cleanup import recover_candidates

        self.assertEqual(
            recover_candidates(self.root / "missing"),
            0,
        )

    def test_recovery_rejects_symlink_before_cleanup(self):
        from ai_factory.patch_cleanup import recover_candidates

        outside = self.root / 'patch-candidate-00013901'
        outside.mkdir(mode=0o700)

        link = self.parent / 'patch-candidate-00013902'
        link.symlink_to(outside, target_is_directory=True)

        with self.assertRaises(RuntimeError):
            recover_candidates(self.root)

        self.assertTrue(self.candidate.exists())
        self.assertTrue(outside.exists())

    def test_recovery_rejects_unknown_file(self):
        from ai_factory.patch_cleanup import recover_candidates

        unknown = self.parent / 'patch-candidate-00015401'
        unknown.write_text("preserve")

        with self.assertRaises(RuntimeError):
            recover_candidates(self.root)

        self.assertTrue(self.candidate.exists())
        self.assertTrue(unknown.exists())

    def test_recovery_rejects_insecure_candidate(self):
        from ai_factory.patch_cleanup import recover_candidates

        unsafe = self.parent / 'patch-candidate-00016601'
        unsafe.mkdir(mode=0o700)
        unsafe.chmod(0o755)

        with self.assertRaises(RuntimeError):
            recover_candidates(self.root)

        self.assertTrue(self.candidate.exists())
        self.assertTrue(unsafe.exists())

    def test_recovery_preserves_external_workspace(self):
        from ai_factory.patch_cleanup import recover_candidates

        outside = self.root / "projects"
        outside.mkdir(mode=0o700)

        protected = outside / "value.py"
        protected.write_text("value = 42")

        recover_candidates(self.root)

        self.assertEqual(
            protected.read_text(),
            "value = 42",
        )

    def test_recovery_root_denied(self):
        from ai_factory.patch_cleanup import recover_candidates

        with patch(
            "ai_factory.patch_cleanup.os.geteuid",
            return_value=0,
        ):
            with self.assertRaises(RuntimeError):
                recover_candidates(self.root)

        self.assertTrue(self.candidate.exists())
