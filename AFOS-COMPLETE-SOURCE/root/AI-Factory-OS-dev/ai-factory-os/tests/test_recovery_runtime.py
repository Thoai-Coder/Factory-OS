import tempfile
import unittest
from types import SimpleNamespace

from ai_factory.store import Store
from ai_factory.recovery_config import RecoveryConfig
from ai_factory.recovery_runtime import (
    runtime_policy,
    build_recovery,
)


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)

        self.cfg = SimpleNamespace(
            mode="nghimmo",
            base_url="https://api.nghimmo.com/v1",
            model="gpt-6.3-astra",
            key_file="/nonexistent/test-credential",
            max_requests_per_day=100,
        )

        self.controller = SimpleNamespace(
            cfg=self.cfg,
            store=self.store,
            stopping=False,
        )

        self.config = RecoveryConfig(
            enabled=True,
            paid_probe_authorized=True,
            max_paid_probes_per_day=2,
        )

    def set(self, key, value):
        with self.store.tx() as c:
            self.store.put(c, key, value)

    def allow(self):
        for key in (
            "emergency_stop",
            "security_blocked",
            "approval_pending",
        ):
            self.set("recovery:" + key, "0")

    def policy(self):
        return runtime_policy(
            self.controller, self.config
        )

    def test_default_disabled(self):
        self.assertIsNone(build_recovery(
            self.controller, RecoveryConfig()
        ))

    def test_missing_safety_state_denied(self):
        policy = self.policy()
        self.assertTrue(policy.emergency_stop)
        self.assertTrue(policy.security_blocked)
        self.assertTrue(policy.approval_pending)

    def test_explicit_safety_state(self):
        self.allow()
        policy = self.policy()
        self.assertFalse(policy.emergency_stop)
        self.assertFalse(policy.security_blocked)
        self.assertFalse(policy.approval_pending)

    def test_budget_from_config(self):
        self.assertEqual(self.policy().daily_limit, 100)
        self.assertEqual(self.policy().probe_limit, 2)

    def test_global_pause(self):
        self.allow()
        self.set("paused", 1)
        self.assertTrue(self.policy().emergency_stop)

    def test_controller_stopping(self):
        self.allow()
        self.controller.stopping = True
        self.assertTrue(self.policy().emergency_stop)

    def test_security_revocation(self):
        self.allow()
        self.set("recovery:security_blocked", 1)
        self.assertTrue(self.policy().security_blocked)

    def test_approval_revocation(self):
        self.allow()
        self.set("recovery:approval_pending", 1)
        self.assertTrue(self.policy().approval_pending)

    def test_mock_mode_denied(self):
        self.cfg.mode = "mock"
        self.assertIsNone(build_recovery(
            self.controller, self.config
        ))

    def test_missing_credential_denied(self):
        self.cfg.key_file = ""
        self.assertIsNone(build_recovery(
            self.controller, self.config
        ))

    def test_build_without_reading_credential(self):
        recovery = build_recovery(
            self.controller, self.config
        )
        self.assertIsNotNone(recovery)
        self.assertEqual(recovery.tick(), "policy_denied")

    def test_invalid_config_denied(self):
        self.assertFalse(runtime_policy(
            self.controller, {}
        ).enabled)

    def test_no_api_requests(self):
        build_recovery(self.controller, self.config)
        self.assertEqual(
            self.store.read("SELECT * FROM api_requests"),
            [],
        )


if __name__ == "__main__":
    unittest.main()
