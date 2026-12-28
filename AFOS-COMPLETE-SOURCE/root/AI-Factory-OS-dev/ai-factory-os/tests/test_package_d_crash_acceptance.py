import os
import signal
import tempfile
import unittest
from pathlib import Path

from ai_factory.store import Store
from ai_factory.recovery_requests import (
    save_request,
    load_request,
    take_request,
    acknowledge_request,
)
from ai_factory.api_recovery_schedule import RecoverySchedule
from ai_factory.recovery_reservation import RecoveryReservation
from ai_factory.recovery_budget import usage_snapshot


class PackageDCrashAcceptanceTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.root = Path(self.tmp.name) / "state"
        self.now = 100000.0

        self.store = Store(
            self.root, clock=lambda: self.now
        )

        with self.store.tx() as c:
            self.store.put(c, "paused", 0)
            self.store.put(c, "api_reason", "quota")
            self.store.put(c, "api_until", self.now + 60)

            for key in (
                "recovery:emergency_stop",
                "recovery:security_blocked",
                "recovery:approval_pending",
            ):
                self.store.put(c, key, 0)

            self.generation = self.store.value(
                c, "api_recovery:generation"
            )

            save_request(self.store, c, {
                "generation": self.generation,
                "created": self.now,
                "pending": True,
            })

    def reopen(self):
        self.store = Store(
            self.root, clock=lambda: self.now
        )

    def pending(self):
        with self.store.tx() as c:
            data = load_request(self.store, c)
            return bool(data and data["pending"])

    def kill_after(self, action):
        pid = os.fork()

        if pid == 0:
            try:
                action()
            except BaseException:
                os._exit(71)

            os.kill(os.getpid(), signal.SIGKILL)
            os._exit(72)

        _, status = os.waitpid(pid, 0)

        self.assertTrue(os.WIFSIGNALED(status))
        self.assertEqual(
            os.WTERMSIG(status), signal.SIGKILL
        )

        self.reopen()

    def test_sigkill_after_peek(self):
        def action():
            assert take_request(
                self.store, consume=False
            )

        self.kill_after(action)
        self.assertTrue(self.pending())

    def test_sigkill_before_ack_commit(self):
        def action():
            with self.store.tx() as c:
                assert acknowledge_request(
                    self.store, c, self.generation
                )
                os.kill(os.getpid(), signal.SIGKILL)

        self.kill_after(action)
        self.assertTrue(self.pending())

    def test_sigkill_after_ack_commit(self):
        def action():
            with self.store.tx() as c:
                assert acknowledge_request(
                    self.store, c, self.generation
                )

        self.kill_after(action)
        self.assertFalse(self.pending())

    def test_sigkill_after_real_reservation(self):
        schedule = RecoverySchedule(self.store)

        ticket = schedule.claim(
            enabled=True, manual=True
        )

        self.assertIsNotNone(ticket)

        def action():
            binding = RecoveryReservation(
                self.store
            ).reserve(
                ticket,
                daily_limit=10,
                probe_limit=3,
                authorized=True,
                security_blocked=False,
                emergency_stop=False,
                request_bytes=128,
                manual=True,
                enforce_persisted_safety=True,
            )

            assert binding["request_id"] > 0

        self.kill_after(action)

        self.assertFalse(self.pending())

        with self.store.tx() as c:
            rows = c.execute(
                "SELECT * FROM api_requests "
                "WHERE purpose='recovery_probe'"
            ).fetchall()

            self.assertEqual(len(rows), 1)
            self.assertEqual(
                rows[0]["status"], "reserved"
            )

        RecoveryReservation(
            self.store
        ).recover_interrupted()

        with self.store.tx() as c:
            rows = c.execute(
                "SELECT * FROM api_requests "
                "WHERE purpose='recovery_probe'"
            ).fetchall()

            self.assertEqual(len(rows), 1)
            self.assertEqual(
                rows[0]["status"], "ambiguous"
            )

            usage = usage_snapshot(c, self.now, 10)

            self.assertEqual(usage["requests"], 1)
            self.assertEqual(usage["remaining"], 9)

            self.assertTrue(
                self.store.api_blocked(c, self.now)
            )

        RecoveryReservation(
            self.store
        ).recover_interrupted()

        with self.store.tx() as c:
            count = c.execute(
                "SELECT COUNT(*) FROM api_requests"
            ).fetchone()[0]

            self.assertEqual(count, 1)

    def test_security_lock_before_reservation(self):
        ticket = RecoverySchedule(self.store).claim(
            enabled=True, manual=True
        )

        self.assertIsNotNone(ticket)

        with self.store.tx() as c:
            self.store.put(
                c, "recovery:security_blocked", 1
            )

        with self.assertRaises(ValueError):
            RecoveryReservation(self.store).reserve(
                ticket,
                daily_limit=10,
                probe_limit=3,
                authorized=True,
                security_blocked=False,
                emergency_stop=False,
                request_bytes=128,
                manual=True,
                enforce_persisted_safety=True,
            )

        self.assertTrue(self.pending())

        with self.store.tx() as c:
            count = c.execute(
                "SELECT COUNT(*) FROM api_requests"
            ).fetchone()[0]

            self.assertEqual(count, 0)

    def test_expired_transient_gate_stays_closed(self):
        with self.store.tx() as c:
            self.store.put(
                c, "recovery:require_verified_api", 1
            )
            self.store.put(c, "api_reason", "rate_limit")
            self.store.put(c, "api_until", self.now - 1)

            self.assertTrue(
                self.store.api_blocked(c, self.now)
            )

        self.reopen()

        with self.store.tx() as c:
            self.assertTrue(
                self.store.api_blocked(c, self.now)
            )

    def test_legacy_backoff_preserved(self):
        with self.store.tx() as c:
            self.store.put(c, "api_reason", "rate_limit")
            self.store.put(c, "api_until", self.now - 1)

            self.assertFalse(
                self.store.api_blocked(c, self.now)
            )

    def test_daily_budget_backoff_not_permanent(self):
        with self.store.tx() as c:
            self.store.put(
                c, "recovery:require_verified_api", 1
            )
            self.store.put(
                c, "api_reason", "daily_request_limit"
            )
            self.store.put(c, "api_until", self.now - 1)

            self.assertFalse(
                self.store.api_blocked(c, self.now)
            )


if __name__ == "__main__":
    unittest.main()
