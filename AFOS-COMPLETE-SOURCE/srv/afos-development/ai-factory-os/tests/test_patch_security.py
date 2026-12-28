import tempfile
import unittest

from ai_factory.config import Config
from ai_factory.store import Store
from ai_factory.provider import ProviderError

from ai_factory.patch_security import (
    assert_safe_export,
    safe_category,
    apply_provider_failure,
)


class PatchSecurityTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.now = 1000000

        self.store = Store(
            self.tmp.name,
            lambda: self.now,
        )

        self.cfg = Config()

    def denied(self, value, **options):
        with self.assertRaisesRegex(
            ProviderError,
            "secret_export_denied",
        ):
            assert_safe_export(value, **options)

    def failure(self, category):
        return apply_provider_failure(
            self.store, self.cfg, category
        )

    def blocked(self):
        with self.store.tx() as conn:
            return self.store.api_blocked(
                conn, self.now
            )

    def test_normal_source_allowed(self):
        assert_safe_export(
            "def add(a, b):\n    return a+b\n"
        )

    def test_private_key_denied(self):
        self.denied(
            "-----BEGIN RSA PRIVATE KEY-----"
        )

    def test_aws_key_denied(self):
        self.denied("AKIA" + "A" * 16)

    def test_api_key_denied(self):
        self.denied("sk-" + "A" * 32)

    def test_github_token_denied(self):
        self.denied("ghp_" + "A" * 36)

    def test_google_key_denied(self):
        self.denied("AIza" + "A" * 35)

    def test_telegram_token_denied(self):
        self.denied(
            "123456789:" + "A" * 35
        )

    def test_bearer_denied(self):
        self.denied(
            "Authorization: Bearer " + "A" * 32
        )

    def test_literal_password_denied(self):
        self.denied(
            'password = "synthetic-test-value"'
        )

    def test_url_credentials_denied(self):
        self.denied(
            "https://user:fake-password@example.invalid"
        )

    def test_known_secret_denied(self):
        secret = "synthetic-opaque-credential"

        self.denied(
            "value = " + secret,
            known_secrets=(secret,),
        )

    def test_utf8_size_limit(self):
        with self.assertRaisesRegex(
            ProviderError, "export_size_limit"
        ):
            assert_safe_export(chr(30028) * 9000)

    def test_unknown_error_not_disclosed(self):
        raw = "synthetic-sensitive-error-value"

        result = safe_category(
            ProviderError(raw)
        )

        self.assertEqual(
            result, "unknown_provider_error"
        )
        self.assertNotIn(raw, result)

    def test_auth_requires_owner(self):
        self.assertEqual(
            self.failure("auth"), "await_owner"
        )

        self.assertTrue(self.blocked())

        self.now += 63072000

        self.assertTrue(self.blocked())

    def test_quota_requires_owner(self):
        self.assertEqual(
            self.failure("quota"), "await_owner"
        )

        self.assertTrue(self.blocked())

    def test_transient_backoff(self):
        for category in (
            "rate_limit",
            "upstream",
            "upstream_timeout",
        ):
            self.assertEqual(
                self.failure(category), "backoff"
            )

        self.assertTrue(self.blocked())

        self.assertEqual(
            self.store.setting("api_failures"),
            "3",
        )

        self.assertGreater(
            float(self.store.setting("api_until")),
            self.now,
        )

    def test_transient_preserves_owner_block(self):
        self.failure("auth")

        self.assertEqual(
            self.failure("upstream"), "await_owner"
        )

        self.assertEqual(
            self.store.setting("api_reason"),
            "auth",
        )

    def test_budget_denial_no_retry(self):
        self.assertEqual(
            self.failure("patch_request_limit"),
            "budget_denied",
        )

        self.assertFalse(self.blocked())

        self.assertEqual(
            self.store.read(
                "SELECT * FROM api_requests"
            ),
            [],
        )
