import unittest
from types import SimpleNamespace

from ai_factory.api_recovery_policy import recovery_class
from ai_factory.controller import Controller
from ai_factory.provider import ProviderError
from ai_factory.recovery_classification import (
    AMBIGUOUS,
    CONTEXT_OVERFLOW,
    PERMANENT,
    TEMPORARY,
    UNKNOWN,
)


class RecoveryClassificationTests(unittest.TestCase):
    def test_provider_error_exposes_diagnostic_class(self):
        self.assertEqual(ProviderError("upstream_timeout").failure_class, AMBIGUOUS)
        self.assertEqual(ProviderError("context_rotate").failure_class, CONTEXT_OVERFLOW)
        self.assertEqual(ProviderError("auth").failure_class, PERMANENT)

    def test_temporary_and_permanent_are_distinct(self):
        self.assertEqual(recovery_class("rate_limit"), TEMPORARY)
        self.assertEqual(recovery_class("quota"), PERMANENT)

    def test_ambiguous_request_is_not_temporary(self):
        for reason in ("network_or_response", "gateway_transport", "ambiguous"):
            with self.subTest(reason=reason):
                self.assertEqual(recovery_class(reason), AMBIGUOUS)

    def test_context_overflow_is_separate(self):
        for reason in ("context_rotate", "provider_context", "payload"):
            with self.subTest(reason=reason):
                self.assertEqual(recovery_class(reason), CONTEXT_OVERFLOW)

    def test_unknown_fails_closed(self):
        self.assertEqual(recovery_class("untrusted_remote_message"), UNKNOWN)
        self.assertEqual(recovery_class(None), UNKNOWN)

    def test_unfinished_worker_boundary_is_interrupted(self):
        controller = Controller.__new__(Controller)
        controller.runner = SimpleNamespace(verifier_id="fixture")
        for reason in (
            "operator_stop",
            "tool_loop_detected",
            "runtime_quota_wall_time",
            "gateway_transport",
            "context_rotate",
        ):
            with self.subTest(reason=reason):
                record = controller._completion_record(
                    None,
                    ok=False,
                    evidence="",
                    end=reason,
                )
                self.assertEqual(record["execution_status"], "interrupted")
                self.assertEqual(record["verification_status"], "not_run")


if __name__ == "__main__":
    unittest.main()
