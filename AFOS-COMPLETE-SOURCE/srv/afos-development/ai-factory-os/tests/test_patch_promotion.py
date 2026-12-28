import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_factory.workspace import Workspace, inventory
from ai_factory.patch_promotion import promote_verified_patch
from ai_factory.patch_verifier import IndependentPatchVerifier


class PatchPromotionTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        root = Path(self.tmp.name)

        self.manager = Workspace(root)
        self.workspace = self.manager.path(1)

        self.candidate = root / "candidate"
        self.candidate.mkdir(mode=0o700)

        for directory in (self.workspace, self.candidate):
            (directory / "src").mkdir()
            (directory / "tests").mkdir()

            (directory / "tests/test_value.py").write_text(
                "import unittest\n"
                "from value import value\n"
                "class ValueTests(unittest.TestCase):\n"
                "    def test_value(self):\n"
                "        self.assertEqual(value, 2)\n"
            )

        self.source = self.workspace / "src/value.py"
        self.source.write_text("value = 1\n")

        self.new_source = self.candidate / "src/value.py"
        self.new_source.write_text("value = 2\n")

        self.baseline = inventory(self.workspace)
        self.before = self.manager.checkpoint(1)

    def execute(self, **overrides):
        options = {
            "expected_inventory": self.baseline,
            "allowed_paths": {"src/value.py"},
            "expected_tests": 1,
            "verifier": IndependentPatchVerifier(
                expected_tests=1,
                may_continue=lambda: True,
                timeout=30
            ),
            "may_continue": lambda: True,
        }

        options.update(overrides)

        return promote_verified_patch(
            self.manager,
            1,
            self.candidate,
            **options
        )

    def assert_original(self):
        self.assertEqual(
            inventory(self.workspace),
            self.baseline
        )

    def test_real_verified_promotion(self):
        result = self.execute()

        self.assertEqual(result["status"], "promoted")
        self.assertEqual(result["before"], self.before)
        self.assertNotEqual(result["before"], result["after"])
        self.assertEqual(
            self.source.read_text(),
            "value = 2\n"
        )

    def test_backup_preserved(self):
        self.execute()

        self.assertEqual(
            inventory(self.manager.snapshots / self.before),
            self.baseline
        )

    def test_protected_tests_preserved(self):
        self.execute()

        self.assertEqual(
            inventory(self.workspace)["tests/test_value.py"],
            self.baseline["tests/test_value.py"]
        )

    def test_wrong_candidate_denied(self):
        self.new_source.write_text("value = 3\n")

        with self.assertRaisesRegex(
            ValueError, "candidate_verification_failed"
        ):
            self.execute()

        self.assert_original()

    def test_unauthorized_path_denied(self):
        with self.assertRaisesRegex(
            ValueError, "patch_scope_violation"
        ):
            self.execute(allowed_paths=set())

        self.assert_original()

    def test_changed_protected_test_denied(self):
        (self.candidate / "tests/test_value.py").write_text(
            "# tampered\n"
        )

        with self.assertRaises(ValueError):
            self.execute()

        self.assert_original()

    def test_changed_workspace_denied(self):
        self.source.write_text("value = 99\n")

        with self.assertRaisesRegex(
            ValueError, "patch_workspace_changed"
        ):
            self.execute()

        self.assertEqual(
            self.source.read_text(),
            "value = 99\n"
        )

    def test_failed_post_verification_rolls_back(self):
        def verify(directory):
            if directory == self.candidate:
                return True, "unittest_passed=1"

            return False, "verification_failed"

        with self.assertRaisesRegex(
            ValueError, "promotion_verification_failed"
        ):
            self.execute(verifier=verify)

        self.assert_original()

    def test_operator_stop_rolls_back(self):
        running = [True]

        def verify(directory):
            if directory == self.workspace:
                running[0] = False

            return True, "unittest_passed=1"

        with self.assertRaisesRegex(
            ValueError, "patch_operator_stop"
        ):
            self.execute(
                verifier=verify,
                may_continue=lambda: running[0]
            )

        self.assert_original()

    def test_root_execution_denied(self):
        with patch(
            "ai_factory.patch_promotion.os.geteuid",
            return_value=0
        ):
            with self.assertRaisesRegex(
                ValueError, "patch_root_execution_denied"
            ):
                self.execute()

        self.assert_original()
