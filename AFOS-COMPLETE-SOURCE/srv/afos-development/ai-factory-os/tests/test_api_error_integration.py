import json
import unittest

from ai_factory.provider import error_category
from ai_factory.api_recovery_policy import (
    alert_message,
    RECOVERABLE_REASONS,
)

class ApiErrorIntegrationTests(unittest.TestCase):

    def classify(self, status, code):
        return error_category(
            status,
            json.dumps({
                "error": {"code": code}
            }).encode(),
        )

    def test_429_insufficient_quota(self):
        self.assertEqual(
            self.classify(429, "insufficient_quota"),
            "quota",
        )

    def test_429_insufficient_balance(self):
        self.assertEqual(
            self.classify(429, "insufficient_balance"),
            "quota",
        )

    def test_billing_limit(self):
        self.assertEqual(
            self.classify(400, "billing_hard_limit_reached"),
            "quota",
        )

    def test_credits_exhausted(self):
        self.assertEqual(
            self.classify(429, "credits_exhausted"),
            "quota",
        )

    def test_rate_limit_preserved(self):
        self.assertEqual(
            self.classify(429, "rate_limit_exceeded"),
            "rate_limit",
        )

    def test_unknown_429(self):
        self.assertEqual(
            error_category(429, b"invalid"),
            "rate_limit",
        )

    def test_auth_preserved(self):
        self.assertEqual(
            error_category(401), "auth"
        )

    def test_payment_required(self):
        self.assertEqual(
            error_category(402), "quota"
        )

    def test_upstream_preserved(self):
        self.assertEqual(
            error_category(503), "upstream"
        )

    def test_payload_preserved(self):
        self.assertEqual(
            error_category(413), "payload"
        )

    def test_network_alert(self):
        self.assertEqual(
            alert_message("network_or_response"),
            alert_message("network"),
        )

    def test_gateway_alert(self):
        self.assertEqual(
            alert_message("gateway_transport"),
            alert_message("network"),
        )

    def test_timeout_alert(self):
        self.assertEqual(
            alert_message("upstream_timeout"),
            alert_message("timeout"),
        )

    def test_task_budget_alert(self):
        self.assertTrue(
            alert_message("task_request_limit")[3]
        )

    def test_security_alert(self):
        self.assertTrue(
            alert_message("secret_export_denied")[3]
        )

    def test_transient_recovery(self):
        for reason in (
            "network_or_response",
            "gateway_transport",
            "upstream_timeout",
        ):
            self.assertIn(reason, RECOVERABLE_REASONS)

    def test_budget_not_recoverable(self):
        self.assertNotIn(
            "task_request_limit", RECOVERABLE_REASONS
        )

    def test_untrusted_message_not_interpreted(self):
        raw = json.dumps({
            "error": {
                "message": "insufficient_quota"
            }
        }).encode()

        self.assertEqual(
            error_category(429, raw),
            "rate_limit",
        )
