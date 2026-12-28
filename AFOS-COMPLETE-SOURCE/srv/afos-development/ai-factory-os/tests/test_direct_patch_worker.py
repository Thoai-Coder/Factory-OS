import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_factory.direct_patch_worker import DirectPatchWorker
from ai_factory.workspace import inventory


class DirectPatchWorkerTests(unittest.TestCase):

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

        self.feedback = {
            "version": 1,
            "category": "assertion",
            "tests_run": 1,
            "expected_tests": 1,
            "failures": [
                {"kind": "FAIL", "category": "assertion"}
            ],
            "fingerprint": "a" * 64,
        }

        self.calls = 0

    def proposal(self, replacement):
        return {
            "path": "src/value.py",
            "before_sha256": self.baseline["src/value.py"],
            "replacement": replacement,
        }

    def execute(self, replacements=None, **overrides):
        values = iter(
            replacements
            if replacements is not None
            else ["value = 2\n"]
        )

        def propose(**kwargs):
            self.calls += 1
            return self.proposal(next(values))

        options = {
            "reason": "verification_failed",
            "feedback": self.feedback,
            "allowed_paths": {"src/value.py"},
            "expected_inventory": self.baseline,
            "expected_tests": 1,
            "candidate_parent": self.parent,
            "propose": propose,
            "may_continue": lambda: True,
            "budget_available": lambda: True,
        }

        options.update(overrides)

        return DirectPatchWorker(
            max_attempts=2
        ).run(self.workspace, **options)

    def assert_original(self):
        self.assertEqual(
            inventory(self.workspace),
            self.baseline,
        )

    def test_first_attempt_succeeds(self):
        result = self.execute()

        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["attempts"], 1)
        self.assertEqual(self.calls, 1)
        self.assertFalse(result["promoted"])
        self.assert_original()

    def test_second_attempt_repairs_failure(self):
        result = self.execute(
            ["value = 3\n", "value = 2\n"]
        )

        self.assertEqual(result["status"], "verified")
        self.assertEqual(self.calls, 2)
        self.assert_original()

    def test_duplicate_patch_stops(self):
        result = self.execute(
            ["value = 3\n", "value = 3\n"]
        )

        self.assertEqual(result["reason"], "duplicate_patch")
        self.assertEqual(self.calls, 2)
        self.assertEqual(list(self.parent.iterdir()), [])
        self.assert_original()

    def test_attempt_limit(self):
        result = self.execute(
            ["value = 3\n", "value = 4\n"]
        )

        self.assertEqual(
            result["reason"], "patch_attempt_limit"
        )
        self.assertEqual(self.calls, 2)
        self.assertEqual(list(self.parent.iterdir()), [])
        self.assert_original()

    def test_security_failure_never_calls_model(self):
        result = self.execute(
            reason="existing_tests_changed"
        )

        self.assertEqual(result["status"], "deferred")
        self.assertEqual(self.calls, 0)

    def test_budget_unavailable(self):
        result = self.execute(
            budget_available=lambda: False
        )

        self.assertEqual(
            result["reason"], "budget_unavailable"
        )
        self.assertEqual(self.calls, 0)

    def test_operator_stop(self):
        result = self.execute(
            may_continue=lambda: False
        )

        self.assertEqual(result["status"], "stopped")
        self.assertEqual(self.calls, 0)

    def test_empty_scope(self):
        result = self.execute(allowed_paths=set())

        self.assertEqual(
            result["reason"], "patch_scope_denied"
        )
        self.assertEqual(self.calls, 0)

    def test_invalid_patch_rejected(self):
        result = self.execute(["def invalid("])

        self.assertEqual(
            result["reason"], "invalid_patch_proposal"
        )
        self.assertEqual(self.calls, 1)
        self.assert_original()

    def test_root_execution_denied(self):
        with patch(
            "ai_factory.direct_patch_worker.os.geteuid",
            return_value=0,
        ):
            with self.assertRaisesRegex(
                ValueError, "patch_root_execution_denied"
            ):
                self.execute()

        self.assertEqual(self.calls, 0)
