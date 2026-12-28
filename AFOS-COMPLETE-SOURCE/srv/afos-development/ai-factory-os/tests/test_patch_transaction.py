import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_factory.patch_transaction import verify_patch_candidate
from ai_factory.workspace import inventory


class PatchTransactionTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        root = Path(self.tmp.name)

        self.workspace = root / "workspace"
        self.parent = root / "candidates"

        self.workspace.mkdir(mode=0o700)
        self.parent.mkdir(mode=0o700)

        (self.workspace / "src").mkdir()
        (self.workspace / "tests").mkdir()

        self.source = self.workspace / "src/value.py"
        self.source.write_text("value = 1\n")

        self.protected = self.workspace / "tests/test_value.py"
        self.protected.write_text("# protected\n")

        self.baseline = inventory(self.workspace)

        self.proposal = {
            "path": "src/value.py",
            "before_sha256": self.baseline["src/value.py"],
            "replacement": "value = 2\n",
        }

    def execute(self, **overrides):
        options = {
            "allowed_paths": {"src/value.py"},
            "expected_inventory": self.baseline,
            "candidate_parent": self.parent,
            "verifier": lambda candidate: (
                True, "unittest_passed=3"
            ),
            "may_continue": lambda: True,
            "expected_tests": 3,
        }

        options.update(overrides)

        return verify_patch_candidate(
            self.workspace,
            self.proposal,
            **options,
        )

    def assert_original(self):
        self.assertEqual(
            inventory(self.workspace),
            self.baseline,
        )

    def assert_clean(self):
        self.assertEqual(list(self.parent.iterdir()), [])
        self.assert_original()

    def test_verified_candidate(self):
        result = self.execute()

        self.assertEqual(result["status"], "verified")
        self.assertFalse(result["promoted"])

        candidate = Path(result["candidate"])

        self.assertEqual(
            (candidate / "src/value.py").read_text(),
            "value = 2\n",
        )

        self.assert_original()

    def test_protected_tests_preserved(self):
        result = self.execute()
        candidate = Path(result["candidate"])

        self.assertEqual(
            inventory(candidate)["tests/test_value.py"],
            self.baseline["tests/test_value.py"],
        )

    def test_failed_verification_discards_candidate(self):
        result = self.execute(
            verifier=lambda candidate: (
                False, "verification_failed"
            )
        )

        self.assertEqual(result["status"], "rejected")
        self.assertIsNone(result["candidate"])
        self.assert_clean()

    def test_wrong_test_count(self):
        result = self.execute(
            verifier=lambda candidate: (
                True, "unittest_passed=2"
            )
        )

        self.assertEqual(result["status"], "rejected")
        self.assert_clean()

    def test_verifier_mutation(self):
        def verifier(candidate):
            (candidate / "tests/test_value.py").write_text(
                "# tampered\n"
            )
            return True, "unittest_passed=3"

        with self.assertRaisesRegex(
            ValueError, "patch_verifier_mutation"
        ):
            self.execute(verifier=verifier)

        self.assert_clean()

    def test_verifier_exception(self):
        def verifier(candidate):
            raise RuntimeError("offline fixture")

        with self.assertRaises(RuntimeError):
            self.execute(verifier=verifier)

        self.assert_clean()

    def test_operator_stop(self):
        with self.assertRaisesRegex(
            ValueError, "patch_operator_stop"
        ):
            self.execute(may_continue=lambda: False)

        self.assert_clean()

    def test_stop_after_verification(self):
        running = [True]

        def verifier(candidate):
            running[0] = False
            return True, "unittest_passed=3"

        with self.assertRaisesRegex(
            ValueError, "patch_operator_stop"
        ):
            self.execute(
                verifier=verifier,
                may_continue=lambda: running[0],
            )

        self.assert_clean()

    def test_unauthorized_scope(self):
        with self.assertRaises(ValueError):
            self.execute(allowed_paths=set())

        self.assert_clean()

    def test_nested_candidate_denied(self):
        with self.assertRaisesRegex(
            ValueError, "unsafe_candidate_parent"
        ):
            self.execute(candidate_parent=self.workspace)

        self.assert_clean()

    def test_insecure_candidate_permissions(self):
        self.parent.chmod(0o755)

        with self.assertRaisesRegex(
            ValueError, "unsafe_candidate_permissions"
        ):
            self.execute()

        self.assert_clean()

    def test_root_execution_denied(self):
        with patch(
            "ai_factory.patch_transaction.os.geteuid",
            return_value=0,
        ):
            with self.assertRaisesRegex(
                ValueError, "patch_root_execution_denied"
            ):
                self.execute()

        self.assert_clean()


if __name__ == "__main__":
    unittest.main()
