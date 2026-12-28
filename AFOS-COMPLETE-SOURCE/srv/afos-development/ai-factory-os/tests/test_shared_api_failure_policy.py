import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ai_factory.store import Store
from ai_factory.controller import Controller
from ai_factory.patch_security import apply_provider_failure


class SharedApiFailurePolicyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name))
        self.cfg = SimpleNamespace(
            max_provider_failures=3
        )

    def fail(self, category):
        return apply_provider_failure(
            self.store, self.cfg, category
        )

    def test_controller_delegates(self):
        controller = SimpleNamespace(
            store=self.store, cfg=self.cfg
        )
        with patch(
            "ai_factory.patch_security.apply_provider_failure"
        ) as handler:
            Controller._api_error(
                controller, "quota"
            )
            handler.assert_called_once_with(
                self.store, self.cfg, "quota"
            )

    def test_transient_reason_persisted(self):
        self.fail("rate_limit")
        self.assertEqual(
            self.store.setting("api_reason"),
            "rate_limit"
        )

    def test_transient_gate_blocked(self):
        self.fail("upstream")
        with self.store.tx() as c:
            self.assertTrue(
                self.store.api_blocked(
                    c, self.store.clock()
                )
            )

    def test_owner_auth_preserved(self):
        self.fail("auth")
        self.fail("rate_limit")
        self.assertEqual(
            self.store.setting("api_reason"),
            "auth"
        )

    def test_owner_quota_preserved(self):
        self.fail("quota")
        self.fail("upstream")
        self.assertEqual(
            self.store.setting("api_reason"),
            "quota"
        )

    def test_daily_limit_preserves_owner(self):
        self.fail("quota")
        self.fail("daily_request_limit")
        self.assertEqual(
            self.store.setting("api_reason"),
            "quota"
        )

    def test_daily_limit_reason(self):
        self.fail("daily_request_limit")
        self.assertEqual(
            self.store.setting("api_reason"),
            "daily_request_limit"
        )

    def test_daily_limit_preserved(self):
        self.fail("daily_request_limit")
        before = self.store.setting("api_until")
        self.fail("rate_limit")
        self.assertEqual(
            self.store.setting("api_until"),
            before
        )
        self.assertEqual(
            self.store.setting("api_reason"),
            "daily_request_limit"
        )

    def test_transient_does_not_shorten_gate(self):
        with self.store.tx() as c:
            until = self.store.clock() + 7200
            self.store.put(c, "api_until", until)
        self.fail("upstream")
        self.assertGreaterEqual(
            float(self.store.setting("api_until")),
            until
        )

    def test_new_incident_invalidates_generation(self):
        self.fail("quota")
        first = self.store.setting(
            "api_recovery:generation"
        )
        self.fail("quota")
        second = self.store.setting(
            "api_recovery:generation"
        )
        self.assertTrue(first)
        self.assertTrue(second)
        self.assertNotEqual(first, second)

    def test_unknown_error_does_not_open_gate(self):
        self.fail("auth")
        self.fail("unknown")
        self.assertEqual(
            self.store.setting("api_reason"),
            "auth"
        )

    def test_local_error_does_not_open_gate(self):
        self.fail("quota")
        self.fail("provider_context")
        self.assertEqual(
            self.store.setting("api_reason"),
            "quota"
        )


if __name__ == "__main__":
    unittest.main()
