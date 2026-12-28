import json
import unittest

from ai_factory.verifier_feedback import (
    build_feedback,
    MAX_FEEDBACK,
    MAX_FAILURES,
)


FAILURE = b"""
FAIL: test_value (test_value.TestValue.test_value)
Traceback (most recent call last):
  File "/work/tests/test_value.py", line 12, in test_value
    self.assertEqual(value(), 1)
AssertionError: expected 1, got 0
----------------------------------------------------------------------
Ran 3 tests in 0.001s
FAILED (failures=1)
"""


class VerifierFeedbackTests(unittest.TestCase):

    def test_assertion_metadata(self):
        report = build_feedback(FAILURE, expected=3)
        self.assertEqual(report["category"], "assertion")
        self.assertEqual(report["tests_run"], 3)
        item = report["failures"][0]
        self.assertEqual(item["exception"], "AssertionError")
        self.assertEqual(item["file"], "tests/test_value.py")
        self.assertEqual(item["line"], 12)

    def test_arbitrary_exception_message_not_retained(self):
        data = FAILURE.replace(
            b"expected 1, got 0",
            b"PRIVATE_VALUE_987654321"
        )
        report = build_feedback(data)
        self.assertNotIn(
            "PRIVATE_VALUE_987654321",
            json.dumps(report)
        )

    def test_fingerprint_stable(self):
        first = build_feedback(FAILURE)
        second = build_feedback(
            FAILURE.replace(b"0.001s", b"1.500s")
        )
        self.assertEqual(
            first["fingerprint"],
            second["fingerprint"]
        )

    def test_different_exception_changes_fingerprint(self):
        first = build_feedback(FAILURE)
        second = build_feedback(
            FAILURE.replace(b"AssertionError", b"TypeError")
        )
        self.assertNotEqual(
            first["fingerprint"],
            second["fingerprint"]
        )

    def test_timeout_classification(self):
        report = build_feedback(b"", reason="timeout")
        self.assertEqual(report["category"], "timeout")

    def test_unknown_reason_is_not_retained(self):
        report = build_feedback(
            b"", reason="PRIVATE_UNKNOWN_REASON"
        )
        self.assertEqual(
            report["category"], "verifier_interrupted"
        )
        self.assertNotIn(
            "PRIVATE_UNKNOWN_REASON", json.dumps(report)
        )

    def test_missing_test_count(self):
        report = build_feedback(b"unexpected output")
        self.assertEqual(
            report["category"], "verifier_execution_failed"
        )

    def test_wrong_test_count(self):
        report = build_feedback(
            b"Ran 2 tests in 0.001s\nOK",
            rc=0,
            expected=3
        )
        self.assertEqual(
            report["category"], "test_count_mismatch"
        )

    def test_host_path_not_retained(self):
        data = FAILURE.replace(
            b"/work/tests/test_value.py",
            b"/root/private/secret.py"
        )
        report = build_feedback(data)
        self.assertNotIn("/root/", json.dumps(report))
        self.assertNotIn("file", report["failures"][0])

    def test_traversal_path_not_retained(self):
        data = FAILURE.replace(
            b"/work/tests/test_value.py",
            b"/work/tests/../secret.py"
        )
        report = build_feedback(data)
        self.assertNotIn("file", report["failures"][0])

    def test_bounded_failure_count_and_size(self):
        report = build_feedback(FAILURE * 1000)
        self.assertLessEqual(
            len(report["failures"]), MAX_FAILURES
        )
        self.assertLessEqual(
            len(json.dumps(report).encode()), MAX_FEEDBACK
        )

    def test_invalid_utf8(self):
        report = build_feedback(b"\xff\xfe" + FAILURE)
        self.assertEqual(report["tests_run"], 3)


if __name__ == "__main__":
    unittest.main()
