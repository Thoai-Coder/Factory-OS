import unittest
import tempfile

from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ai_factory.runner import CodexRunner


FAILURE = b"""
FAIL: test_value (test_value.TestValue.test_value)
Traceback (most recent call last):
  File "/work/tests/test_value.py", line 12, in test_value
    self.assertEqual(value(), 1)
AssertionError: PRIVATE_EXCEPTION_VALUE
----------------------------------------------------------------------
Ran 3 tests in 0.001s
FAILED (failures=1)
"""

SUCCESS = b"""
----------------------------------------------------------------------
Ran 3 tests in 0.001s
OK
"""


class RunnerFeedbackTests(unittest.TestCase):

    def setUp(self):
        self.workspace_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.workspace_tmp.cleanup)
        self.workspace = Path(self.workspace_tmp.name)
        self.store = Mock()
        self.store.tx.side_effect = lambda: nullcontext(None)
        self.store.may_continue.return_value = True

        self.runner = SimpleNamespace(
            store=self.store,
            stopping=lambda: False,
            last_verifier_feedback={"old": True}
        )

        self.task = {
            "id": 1,
            "kind": "work",
            "attempts": 1,
            "_session_id": "feedback-fixture",
            "_expected_test_count": 3
        }

    def verify(self, rc, output, reason=""):
        with patch(
            "ai_factory.runner.sandbox_args",
            return_value=[]
        ), patch(
            "ai_factory.runner.bounded_process",
            return_value=(rc, output, reason)
        ):
            return CodexRunner.verify(
                self.runner,
                self.task,
                self.workspace
            )

    def test_failed_verification_creates_feedback(self):
        ok, evidence = self.verify(1, FAILURE)

        self.assertFalse(ok)
        self.assertEqual(evidence, "verification_failed")

        report = self.runner.last_verifier_feedback

        self.assertEqual(report["category"], "assertion")
        self.assertEqual(report["tests_run"], 3)
        self.assertEqual(
            report["failures"][0]["exception"],
            "AssertionError"
        )
        self.assertEqual(
            report["failures"][0]["file"],
            "tests/test_value.py"
        )

    def test_event_excludes_raw_exception(self):
        self.verify(1, FAILURE)

        self.store.event.assert_called_once()

        message = self.store.event.call_args.args[-1]

        self.assertNotIn("PRIVATE_EXCEPTION_VALUE", message)
        self.assertNotIn("Traceback", message)
        self.assertIn("category=assertion", message)
        self.assertIn("fingerprint=", message)

    def test_success_clears_previous_feedback(self):
        ok, evidence = self.verify(0, SUCCESS)

        self.assertTrue(ok)
        self.assertEqual(evidence, "unittest_passed=3")
        self.assertIsNone(self.runner.last_verifier_feedback)
        self.store.event.assert_not_called()

    def test_timeout_creates_feedback(self):
        ok, evidence = self.verify(1, b"", "timeout")

        self.assertFalse(ok)
        self.assertEqual(evidence, "verification_failed")
        self.assertEqual(
            self.runner.last_verifier_feedback["category"],
            "timeout"
        )

    def test_wrong_count_creates_feedback(self):
        ok, evidence = self.verify(
            0, SUCCESS.replace(b"Ran 3", b"Ran 2")
        )

        self.assertFalse(ok)
        self.assertEqual(evidence, "verification_failed")
        self.assertEqual(
            self.runner.last_verifier_feedback["category"],
            "test_count_mismatch"
        )


if __name__ == "__main__":
    unittest.main()
