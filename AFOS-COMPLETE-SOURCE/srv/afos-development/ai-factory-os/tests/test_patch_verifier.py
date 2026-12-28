import tempfile
import unittest
from pathlib import Path

from ai_factory.patch_verifier import (
    IndependentPatchVerifier,
    verification_passed,
)
from ai_factory.patch_transaction import verify_patch_candidate
from ai_factory.workspace import inventory


class PatchVerifierTests(unittest.TestCase):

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

        (self.workspace / "src/value.py").write_text(
            "value = 1\n"
        )

        (self.workspace / "tests/test_value.py").write_text(
            "import unittest\n"
            "from value import value\n"
            "class ValueTests(unittest.TestCase):\n"
            "    def test_value(self):\n"
            "        self.assertEqual(value, 2)\n"
        )

        self.baseline = inventory(self.workspace)

    def verifier(self, expected=1, running=None):
        return IndependentPatchVerifier(
            expected_tests=expected,
            may_continue=(
                running if running is not None
                else lambda: True
            ),
            timeout=30,
        )

    def transaction(self, replacement, verifier):
        return verify_patch_candidate(
            self.workspace,
            {
                "path": "src/value.py",
                "before_sha256": self.baseline[
                    "src/value.py"
                ],
                "replacement": replacement,
            },
            allowed_paths={"src/value.py"},
            expected_inventory=self.baseline,
            candidate_parent=self.parent,
            verifier=verifier,
            may_continue=lambda: True,
            expected_tests=1,
        )

    def test_real_sandbox_accepts_correct_patch(self):
        result = self.transaction(
            "value = 2\n",
            self.verifier(),
        )

        self.assertEqual(result["status"], "verified")
        self.assertFalse(result["promoted"])
        self.assertEqual(
            inventory(self.workspace), self.baseline
        )

    def test_real_sandbox_rejects_wrong_patch(self):
        verifier = self.verifier()

        result = self.transaction(
            "value = 3\n",
            verifier,
        )

        self.assertEqual(result["status"], "rejected")
        self.assertEqual(list(self.parent.iterdir()), [])
        self.assertEqual(
            inventory(self.workspace), self.baseline
        )
        self.assertIsNotNone(verifier.last_feedback)

    def test_real_sandbox_rejects_wrong_count(self):
        result = self.transaction(
            "value = 2\n",
            self.verifier(expected=2),
        )

        self.assertEqual(result["status"], "rejected")
        self.assertEqual(list(self.parent.iterdir()), [])

    def test_operator_stop(self):
        verifier = self.verifier(
            running=lambda: False
        )

        self.assertEqual(
            verifier(self.workspace),
            (False, "operator_stop"),
        )

    def test_valid_test_output(self):
        output = b"Ran 1 test in 0.001s\n\nOK\n"

        self.assertTrue(
            verification_passed(0, output, "", 1)
        )

    def test_duplicate_test_summary_rejected(self):
        output = (
            b"Ran 1 test in 0.001s\n\nOK\n"
            b"Ran 1 test in 0.001s\n\nOK\n"
        )

        self.assertFalse(
            verification_passed(0, output, "", 1)
        )

    def test_skipped_test_rejected(self):
        output = (
            b"test_value ... skipped 'fixture'\n"
            b"Ran 1 test in 0.001s\n\nOK\n"
        )

        self.assertFalse(
            verification_passed(0, output, "", 1)
        )

    def test_failed_process_never_accepted(self):
        output = b"Ran 1 test in 0.001s\n\nOK\n"

        self.assertFalse(
            verification_passed(1, output, "", 1)
        )

        self.assertFalse(
            verification_passed(
                0, output, "timeout", 1
            )
        )
