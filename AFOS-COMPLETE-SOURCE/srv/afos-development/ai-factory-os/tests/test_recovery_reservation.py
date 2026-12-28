import tempfile
import unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

from ai_factory.store import Store
from ai_factory.api_recovery_schedule import (
    RecoverySchedule,
    LEASE_SECONDS,
)
from ai_factory.recovery_reservation import (
    RecoveryReservation,
    GENERATION,
)


class ReservationTests(unittest.TestCase):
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

        self.schedule = RecoverySchedule(self.store)

        self.ticket = self.schedule.claim(
            enabled=True, manual=True
        )

        self.worker = RecoveryReservation(self.store)

    def reserve(self, **changes):
        options = {
            "daily_limit": 120,
            "probe_limit": 3,
            "authorized": True,
            "security_blocked": False,
            "emergency_stop": False,
            "request_bytes": 128,
        }

        options.update(changes)

        return self.worker.reserve(
            self.ticket, **options
        )

    def ledger(self):
        return self.store.read(
            "SELECT * FROM api_requests ORDER BY id"
        )

    def test_atomic_reservation(self):
        binding = self.reserve()

        rows = self.ledger()

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "reserved")
        self.assertEqual(rows[0]["purpose"], "recovery_probe")
        self.assertEqual(rows[0]["id"], binding["request_id"])
        self.assertIsNone(rows[0]["task_id"])
        self.assertIsNone(rows[0]["session_id"])

    def test_default_denied(self):
        with self.assertRaises(ValueError):
            self.worker.reserve(
                self.ticket,
                daily_limit=120,
                request_bytes=128,
            )

        self.assertEqual(len(self.ledger()), 0)

    def test_duplicate_denied(self):
        self.reserve()

        with self.assertRaises(ValueError):
            self.reserve()

        self.assertEqual(len(self.ledger()), 1)

    def test_concurrent_reservation(self):
        def attempt():
            try:
                self.reserve()
                return True
            except ValueError:
                return False

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(
                pool.map(lambda _: attempt(), range(4))
            )

        self.assertEqual(sum(results), 1)
        self.assertEqual(len(self.ledger()), 1)

    def test_daily_budget(self):
        with self.store.tx() as c:
            c.execute(
                "INSERT INTO api_requests("
                "purpose,started,request_bytes"
                ") VALUES('work',?,100)",
                (self.now,),
            )

        with self.assertRaises(ValueError):
            self.reserve(daily_limit=1)

        self.assertEqual(len(self.ledger()), 1)

    def test_probe_cap(self):
        with self.assertRaises(ValueError):
            self.reserve(probe_limit=4)

    def test_no_authorization(self):
        with self.assertRaises(ValueError):
            self.reserve(authorized=False)

    def test_security_denied(self):
        with self.assertRaises(ValueError):
            self.reserve(security_blocked=True)

    def test_emergency_stop(self):
        with self.assertRaises(ValueError):
            self.reserve(emergency_stop=True)

    def test_operator_pause(self):
        with self.store.tx() as c:
            self.store.put(c, "paused", 1)

        with self.assertRaises(ValueError):
            self.reserve()

    def test_expired_ticket(self):
        self.now += LEASE_SECONDS

        with self.assertRaises(ValueError):
            self.reserve()

    def test_request_size(self):
        with self.assertRaises(ValueError):
            self.reserve(request_bytes=4097)

    def test_same_reason_new_generation(self):
        with self.store.tx() as c:
            first = self.store.value(c, GENERATION)
            self.store.put(c, "api_reason", "quota")
            second = self.store.value(c, GENERATION)

        self.assertNotEqual(first, second)

    def test_completion(self):
        binding = self.reserve()

        self.assertTrue(
            self.worker.complete(
                binding,
                "ok",
                {"input_tokens": 10, "output_tokens": 2},
            )
        )

        row = self.ledger()[0]

        self.assertEqual(row["status"], "ok")
        self.assertEqual(row["input_tokens"], 10)
        self.assertEqual(row["output_tokens"], 2)

    def test_completion_idempotent(self):
        binding = self.reserve()

        self.assertTrue(
            self.worker.complete(binding, "ok")
        )

        self.assertFalse(
            self.worker.complete(binding, "ok")
        )

    def test_forged_binding(self):
        binding = self.reserve()
        binding["request_id"] += 1

        self.assertFalse(
            self.worker.complete(binding, "ok")
        )

        self.assertEqual(
            self.ledger()[0]["status"], "reserved"
        )

    def test_interrupted_probe(self):
        self.reserve()

        self.assertEqual(
            self.worker.recover_interrupted(), 1
        )

        self.assertEqual(
            self.worker.recover_interrupted(), 0
        )

        self.assertEqual(
            self.ledger()[0]["status"], "ambiguous"
        )

    def test_unknown_usage_preserved(self):
        binding = self.reserve()

        self.worker.complete(binding, "ambiguous")

        row = self.ledger()[0]

        self.assertIsNone(row["input_tokens"])
        self.assertIsNone(row["output_tokens"])

    def test_success_does_not_clear_gate(self):
        binding = self.reserve()
        self.worker.complete(binding, "ok")

        with self.store.tx() as c:
            self.assertTrue(
                self.store.api_blocked(c, self.now)
            )

    def test_restart_preserves_reservation(self):
        binding = self.reserve()

        reopened = Store(
            Path(self.tmp.name),
            clock=lambda: self.now,
        )

        worker = RecoveryReservation(reopened)

        self.assertTrue(
            worker.complete(binding, "ok")
        )

        self.assertEqual(len(self.ledger()), 1)
