import unittest

from ai_factory.failure_classifier import classify_failure


class FailureClassifierTests(unittest.TestCase):

    def report(self, category="assertion", actual=3, expected=3):
        return {
            "version": 1,
            "category": category,
            "tests_run": actual,
            "expected_tests": expected,
            "failures": [
                {
                    "kind": "FAIL",
                    "category": category,
                }
            ],
            "fingerprint": "a" * 64,
        }

    def test_source_assertion(self):
        result = classify_failure(
            "verification_failed", self.report()
        )
        self.assertEqual(result["category"], "source_code")
        self.assertTrue(result["model_candidate"])
        self.assertFalse(result["execution_authorized"])

    def test_source_syntax(self):
        result = classify_failure(
            "verification_failed", self.report("syntax")
        )
        self.assertEqual(result["category"], "source_code")

    def test_security_has_priority(self):
        result = classify_failure(
            "existing_tests_changed", self.report()
        )
        self.assertEqual(result["category"], "security")
        self.assertFalse(result["model_candidate"])

    def test_operator_stop(self):
        result = classify_failure(
            "operator_stop", self.report()
        )
        self.assertEqual(result["category"], "operator")

    def test_api_auth_and_quota(self):
        for reason in ("auth", "quota"):
            with self.subTest(reason=reason):
                result = classify_failure(reason)
                self.assertEqual(
                    result["recommended_action"], "await_owner"
                )
                self.assertFalse(result["model_candidate"])

    def test_api_transient(self):
        result = classify_failure("rate_limit")
        self.assertEqual(result["category"], "api_transient")
        self.assertFalse(result["model_candidate"])

    def test_budget_exhausted(self):
        for reason in (
            "daily_request_limit",
            "task_request_limit",
            "session_limit",
            "stagnant",
        ):
            with self.subTest(reason=reason):
                result = classify_failure(reason)
                self.assertEqual(result["category"], "budget")
                self.assertFalse(result["model_candidate"])

    def test_context_failure(self):
        result = classify_failure("invalid_handoff")
        self.assertEqual(result["category"], "context")

    def test_dependency_failure(self):
        result = classify_failure(
            "verification_failed",
            self.report("dependency")
        )
        self.assertEqual(result["category"], "environment")
        self.assertFalse(result["model_candidate"])

    def test_count_mismatch_precedes_code_repair(self):
        result = classify_failure(
            "verification_failed",
            self.report("assertion", actual=2, expected=3)
        )
        self.assertEqual(result["category"], "test_count")
        self.assertFalse(result["model_candidate"])

    def test_invalid_feedback_rejected(self):
        result = classify_failure(
            "verification_failed",
            {"category": "untrusted"}
        )
        self.assertEqual(
            result["recommended_action"],
            "reject_invalid_feedback"
        )
        self.assertFalse(result["model_candidate"])

    def test_unknown_never_authorizes_execution(self):
        for reason in ("unknown", None, "arbitrary"):
            with self.subTest(reason=reason):
                result = classify_failure(reason)
                self.assertFalse(result["model_candidate"])
                self.assertFalse(result["execution_authorized"])
