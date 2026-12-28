import tempfile
import unittest

from ai_factory.store import Store
from ai_factory.recovery_transaction import RecoveryTransaction
from ai_factory.recovery_coordinator import RecoveryCoordinator


class RecoveryAtomicSafetyTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.now = 1800000000

        self.store = Store(
            self.tmp.name,
            clock=lambda: self.now,
        )

        with self.store.tx() as c:
            self.store.put(c, "paused", 0)
            self.store.put(c, "api_reason", "quota")

            for key in (
                "recovery:emergency_stop",
                "recovery:security_blocked",
                "recovery:approval_pending",
            ):
                self.store.put(c, key, 0)

        self.transaction = RecoveryTransaction(
            self.store,
            enforce_persisted_safety=True,
        )

    def put(self, key, value):
        with self.store.tx() as c:
            self.store.put(c, key, value)

    def apply(self):
        # Simulate an earlier permissive policy snapshot.
        # The current SQLite safety state must take precedence.
        return self.transaction.apply(
            {},
            verified_at=self.now,
            credential_valid=True,
            model_ready=True,
            enabled=True,
            emergency_stop=False,
            security_blocked=False,
            approval_pending=False,
            daily_limit=100,
        )

    def test_late_emergency_stop(self):
        self.put("recovery:emergency_stop", 1)

        self.assertEqual(
            self.apply(),
            (False, "emergency_stop"),
        )

    def test_late_security_lock(self):
        self.put("recovery:security_blocked", 1)

        self.assertEqual(
            self.apply(),
            (False, "security_blocked"),
        )

    def test_late_approval_lock(self):
        self.put("recovery:approval_pending", 1)

        self.assertEqual(
            self.apply(),
            (False, "approval_pending"),
        )

    def test_late_operator_pause(self):
        self.put("paused", 1)

        self.assertEqual(
            self.apply(),
            (False, "operator_paused"),
        )

    def test_invalid_lock_denied(self):
        self.put("recovery:security_blocked", "invalid")

        self.assertEqual(
            self.apply(),
            (False, "security_blocked"),
        )

    def test_missing_lock_denied(self):
        with tempfile.TemporaryDirectory() as root:
            store = Store(root, clock=lambda: self.now)

            transaction = RecoveryTransaction(
                store,
                enforce_persisted_safety=True,
            )

            result = transaction.apply(
                {},
                verified_at=self.now,
                daily_limit=100,
            )

            self.assertEqual(
                result,
                (False, "emergency_stop"),
            )

    def test_pending_approval_task_denied(self):
        project = self.store.project(
            "Atomic safety",
            "Offline verification",
        )

        task = self.store.submit(
            project,
            "Review",
            "Verify pending approval",
            "work",
            3,
        )

        with self.store.tx() as c:
            c.execute(
                "UPDATE tasks "
                "SET status='waiting_approval' "
                "WHERE id=?",
                (task,),
            )

        self.assertEqual(
            self.apply(),
            (False, "approval_pending"),
        )

    def test_open_locks_do_not_bypass_evidence(self):
        self.assertEqual(
            self.apply(),
            (False, "invalid_binding"),
        )

    def test_api_gate_preserved(self):
        self.put("recovery:security_blocked", 1)

        self.apply()

        self.assertEqual(
            self.store.setting("api_reason"),
            "quota",
        )

    def test_no_api_requests_created(self):
        self.put("recovery:security_blocked", 1)

        self.apply()

        self.assertEqual(
            self.store.read(
                "SELECT COUNT(*) AS n FROM api_requests"
            )[0]["n"],
            0,
        )

    def test_lock_not_cleared(self):
        self.put("recovery:emergency_stop", 1)

        self.apply()

        self.assertEqual(
            self.store.setting(
                "recovery:emergency_stop"
            ),
            "1",
        )

    def test_invalid_enforcement_type(self):
        with self.assertRaises(ValueError):
            RecoveryTransaction(
                self.store,
                enforce_persisted_safety=1,
            )

    def test_coordinator_enforcement(self):
        coordinator = RecoveryCoordinator(
            self.store,
            "fixture-model",
            lambda wire: None,
            lambda: None,
            enforce_persisted_safety=True,
        )

        self.assertTrue(
            coordinator.transaction.enforce_persisted_safety
        )

    def test_restart_preserves_denial(self):
        self.put("recovery:security_blocked", 1)

        self.store = Store(
            self.tmp.name,
            clock=lambda: self.now,
        )

        self.transaction = RecoveryTransaction(
            self.store,
            enforce_persisted_safety=True,
        )

        self.assertEqual(
            self.apply(),
            (False, "security_blocked"),
        )


if __name__ == "__main__":
    unittest.main()
