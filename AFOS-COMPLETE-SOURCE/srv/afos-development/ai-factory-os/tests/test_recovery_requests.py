import tempfile
import unittest

from types import SimpleNamespace

from ai_factory.store import Store
from ai_factory.recovery_config import RecoveryConfig
from ai_factory.recovery_requests import (
    KEY,
    load_request,
    request_check,
    take_request,
)


class RecoveryRequestTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.now = 1800000000
        self.store = Store(self.tmp.name)
        self.store.clock = lambda: self.now

        self.cfg = SimpleNamespace(
            recovery=RecoveryConfig(
                enabled=True,
                paid_probe_authorized=True,
                max_paid_probes_per_day=2,
            )
        )

        with self.store.tx() as c:
            self.store.put(c, "api_reason", "quota")
            self.store.put(
                c, "api_until", self.now+86400
            )

            for key in (
                "recovery:emergency_stop",
                "recovery:security_blocked",
                "recovery:approval_pending",
            ):
                self.store.put(c, key, 0)

    def request(self):
        with self.store.tx() as c:
            return request_check(
                self.store, c, self.cfg
            )

    def setting(self, key, value):
        with self.store.tx() as c:
            self.store.put(c, key, value)

    def test_queue(self):
        self.assertEqual(self.request(), "queued")

    def test_consume_once(self):
        self.request()
        self.assertTrue(take_request(self.store))
        self.assertFalse(take_request(self.store))

    def test_rate_limit(self):
        self.request()
        self.assertEqual(
            self.request(), "rate_limited"
        )

    def test_pending_deduplication(self):
        self.request()
        self.now += 61
        self.assertEqual(
            self.request(), "already_pending"
        )

    def test_expiration(self):
        self.request()
        self.now += 901
        self.assertFalse(take_request(self.store))

    def test_new_request_after_expiration(self):
        self.request()
        self.now += 901
        self.assertEqual(self.request(), "queued")

    def test_changed_incident(self):
        self.request()
        self.setting("api_reason", "auth")
        self.assertFalse(take_request(self.store))

    def test_new_incident_request(self):
        self.request()
        self.setting("api_reason", "auth")
        self.assertEqual(self.request(), "queued")

    def test_paused(self):
        self.setting("paused", 1)
        self.assertEqual(self.request(), "paused")

    def test_pause_after_request(self):
        self.request()
        self.setting("paused", 1)
        self.assertFalse(take_request(self.store))

    def test_gate_open(self):
        self.setting("api_reason", "")
        self.setting("api_until", 0)
        self.assertEqual(self.request(), "gate_open")

    def test_budget_gate(self):
        self.setting(
            "api_reason", "daily_request_limit"
        )
        self.assertEqual(
            self.request(), "not_recoverable"
        )

    def test_no_authorization(self):
        self.cfg.recovery = RecoveryConfig()
        self.assertEqual(
            self.request(), "not_authorized"
        )

    def test_emergency_stop(self):
        self.setting("recovery:emergency_stop", 1)
        self.assertEqual(
            self.request(), "safety_blocked"
        )

    def test_security_block(self):
        self.setting("recovery:security_blocked", 1)
        self.assertEqual(
            self.request(), "safety_blocked"
        )

    def test_approval_block(self):
        self.setting("recovery:approval_pending", 1)
        self.assertEqual(
            self.request(), "safety_blocked"
        )

    def test_missing_safety_state(self):
        with self.store.tx() as c:
            c.execute(
                "DELETE FROM settings WHERE key=?",
                ("recovery:security_blocked",)
            )

        self.assertEqual(
            self.request(), "safety_blocked"
        )

    def test_persistent_request(self):
        self.request()

        reopened = Store(self.tmp.name)
        reopened.clock = lambda: self.now

        self.assertTrue(take_request(reopened))
        self.assertFalse(take_request(reopened))

    def test_corrupt_request(self):
        self.setting(KEY, "invalid-json")

        with self.store.tx() as c:
            self.assertIsNone(
                load_request(self.store, c)
            )

        self.assertFalse(take_request(self.store))

    def test_future_request(self):
        self.request()
        self.now -= 1
        self.assertFalse(take_request(self.store))

    def test_no_api_requests(self):
        self.request()
        take_request(self.store)

        self.assertEqual(
            self.store.read(
                "SELECT * FROM api_requests"
            ),
            [],
        )

    def test_gate_preserved(self):
        self.request()
        take_request(self.store)

        self.assertEqual(
            self.store.setting("api_reason"),
            "quota",
        )


if __name__ == "__main__":
    unittest.main()
