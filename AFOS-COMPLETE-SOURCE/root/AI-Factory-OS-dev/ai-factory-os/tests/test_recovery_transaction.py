import tempfile
import unittest
from pathlib import Path

from ai_factory.store import Store
from ai_factory.api_recovery_schedule import RecoverySchedule
from ai_factory.recovery_reservation import RecoveryReservation
from ai_factory.recovery_transaction import RecoveryTransaction


class RecoveryTransactionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.now = 1800000000

        self.store = Store(
            Path(self.tmp.name),
            clock=lambda: self.now,
        )

        with self.store.tx() as c:
            self.store.put(c, "api_reason", "quota")
            self.store.put(c, "api_until", self.now+86400)

        schedule = RecoverySchedule(self.store)

        ticket = schedule.claim(
            enabled=True,
            manual=True,
        )

        self.reservation = RecoveryReservation(
            self.store
        )

        self.binding = self.reservation.reserve(
            ticket,
            daily_limit=120,
            probe_limit=3,
            authorized=True,
            security_blocked=False,
            emergency_stop=False,
            request_bytes=128,
        )

        self.transaction = RecoveryTransaction(
            self.store
        )

    def complete(self, status="ok"):
        self.assertTrue(
            self.reservation.complete(
                self.binding,
                status,
                {
                    "input_tokens": 10,
                    "output_tokens": 2,
                },
            )
        )

    def apply(self, **changes):
        options = {
            "verified_at": self.now,
            "credential_valid": True,
            "model_ready": True,
            "enabled": True,
            "emergency_stop": False,
            "security_blocked": False,
            "approval_pending": False,
            "daily_limit": 120,
        }

        options.update(changes)

        return self.transaction.apply(
            self.binding,
            **options,
        )

    def blocked(self):
        with self.store.tx() as c:
            return self.store.api_blocked(
                c, self.now
            )

    def ledger(self):
        return [
            dict(row)
            for row in self.store.read(
                "SELECT * FROM api_requests ORDER BY id"
            )
        ]

    def test_verified_recovery(self):
        self.complete()
        self.assertEqual(
            self.apply(),
            (True, "recovered"),
        )
        self.assertFalse(self.blocked())

    def test_disabled_by_default(self):
        self.complete()

        result = self.transaction.apply(
            self.binding
        )

        self.assertFalse(result[0])
        self.assertTrue(self.blocked())

    def test_unfinished_probe(self):
        self.assertFalse(self.apply()[0])
        self.assertTrue(self.blocked())

    def test_ambiguous_probe(self):
        self.complete("ambiguous")
        self.assertFalse(self.apply()[0])
        self.assertTrue(self.blocked())

    def test_quota_probe_failure(self):
        self.complete("quota")
        self.assertFalse(self.apply()[0])
        self.assertTrue(self.blocked())

    def test_disabled_recovery(self):
        self.complete()
        self.assertFalse(
            self.apply(enabled=False)[0]
        )

    def test_unverified_credential(self):
        self.complete()
        self.assertFalse(
            self.apply(credential_valid=False)[0]
        )

    def test_unverified_model(self):
        self.complete()
        self.assertFalse(
            self.apply(model_ready=False)[0]
        )

    def test_operator_pause(self):
        self.complete()

        with self.store.tx() as c:
            self.store.put(c, "paused", 1)

        self.assertFalse(self.apply()[0])
        self.assertTrue(self.blocked())

    def test_emergency_stop(self):
        self.complete()
        self.assertFalse(
            self.apply(emergency_stop=True)[0]
        )

    def test_security_block(self):
        self.complete()
        self.assertFalse(
            self.apply(security_blocked=True)[0]
        )

    def test_approval_pending(self):
        self.complete()
        self.assertFalse(
            self.apply(approval_pending=True)[0]
        )

    def test_budget_exhausted(self):
        self.complete()
        self.assertFalse(
            self.apply(daily_limit=1)[0]
        )
        self.assertTrue(self.blocked())

    def test_stale_evidence(self):
        self.complete()
        old = self.now
        self.now += 121

        self.assertFalse(
            self.apply(verified_at=old)[0]
        )

    def test_future_evidence(self):
        self.complete()

        self.assertFalse(
            self.apply(verified_at=self.now+1)[0]
        )

    def test_nonfinite_evidence(self):
        self.complete()

        self.assertFalse(
            self.apply(verified_at=float("nan"))[0]
        )

    def test_new_block_same_reason(self):
        self.complete()

        with self.store.tx() as c:
            self.store.put(c, "api_reason", "quota")

        self.assertFalse(self.apply()[0])
        self.assertTrue(self.blocked())

    def test_new_block_different_reason(self):
        self.complete()

        with self.store.tx() as c:
            self.store.put(c, "api_reason", "auth")

        self.assertFalse(self.apply()[0])
        self.assertTrue(self.blocked())

    def test_forged_binding(self):
        self.complete()
        self.binding["request_id"] += 1

        self.assertFalse(self.apply()[0])
        self.assertTrue(self.blocked())

    def test_idempotent_recovery(self):
        self.complete()

        self.assertTrue(self.apply()[0])
        self.assertFalse(self.apply()[0])

        rows = self.store.read(
            "SELECT * FROM events "
            "WHERE kind='api_recovered'"
        )

        self.assertEqual(len(rows), 1)

    def test_ledger_preserved(self):
        self.complete()
        before = self.ledger()

        self.assertTrue(self.apply()[0])
        self.assertEqual(before, self.ledger())

    def test_restart_recovery(self):
        self.complete()

        reopened = Store(
            Path(self.tmp.name),
            clock=lambda: self.now,
        )

        self.transaction = RecoveryTransaction(
            reopened
        )

        self.assertTrue(self.apply()[0])
        self.assertFalse(self.blocked())

    def test_persistent_notification(self):
        self.complete()
        self.assertTrue(self.apply()[0])

        rows = self.store.read(
            """
            SELECT o.id FROM outbox o
            JOIN events e ON e.id=o.event_id
            WHERE e.kind='api_recovered'
            AND o.sent IS NULL
            """
        )

        self.assertEqual(len(rows), 1)

    def test_expired_lease(self):
        self.complete()
        self.now += 181

        self.assertFalse(self.apply()[0])
        self.assertTrue(self.blocked())

    def test_invalid_budget(self):
        self.complete()

        self.assertFalse(
            self.apply(daily_limit=True)[0]
        )
