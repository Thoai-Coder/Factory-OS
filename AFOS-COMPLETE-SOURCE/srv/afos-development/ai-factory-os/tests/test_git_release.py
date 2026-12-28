import subprocess
import tempfile
import unittest
from pathlib import Path

from ai_factory.git_release import GitReleaseManager


class GitReleaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="af-release-")
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.repo = root / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "test@example.invalid"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "test"], check=True)
        (self.repo / "README").write_text("one")
        subprocess.run(["git", "-C", str(self.repo), "add", "README"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-qm", "initial"], check=True)
        self.manager = GitReleaseManager(self.repo, root / "state")

    def test_worktree_release_approval_activation_and_rollback(self):
        first = self.manager.create_worktree("wt-one", "HEAD")
        prepared = self.manager.prepare("release-one", "wt-one", evidence="unittest_passed=10")
        with self.assertRaisesRegex(ValueError, "release_approval_required"):
            self.manager.activate("release-one", verify=lambda: True)
        self.manager.approve("release-one", operator="owner")
        active = self.manager.activate("release-one", verify=lambda: True)
        self.assertEqual(active["state"], "active")
        self.assertEqual(self.manager.active()["release_id"], "release-one")
        self.assertEqual(first["commit"], prepared["commit"])
        rolled = self.manager.rollback("release-one", operator="owner")
        self.assertEqual(rolled["state"], "rolled_back")
        self.assertIsNone(self.manager.active())

    def test_invalid_evidence_and_ref_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "invalid_git_ref"):
            self.manager.create_worktree("wt", "--help")
        wt = self.manager.create_worktree("wt", "HEAD")
        with self.assertRaisesRegex(ValueError, "release_evidence_required"):
            self.manager.prepare("release", wt["worktree_id"], evidence="PASS")

    def test_duplicate_and_unapproved_rollback_are_denied(self):
        self.manager.create_worktree("wt", "HEAD")
        self.manager.prepare("release", "wt", evidence="unittest_passed=1")
        with self.assertRaisesRegex(ValueError, "release_exists"):
            self.manager.prepare("release", "wt", evidence="unittest_passed=1")
        with self.assertRaisesRegex(ValueError, "release_not_active"):
            self.manager.rollback("release", operator="owner")

    def test_failed_verification_does_not_activate(self):
        self.manager.create_worktree("wt", "HEAD")
        self.manager.prepare("release", "wt", evidence="unittest_passed=1")
        self.manager.approve("release", operator="owner")
        with self.assertRaisesRegex(ValueError, "release_verification_failed"):
            self.manager.activate("release", verify=lambda: False)
        self.assertIsNone(self.manager.active())


if __name__ == "__main__":
    unittest.main()
