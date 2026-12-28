import tempfile
import unittest
from pathlib import Path

from ai_factory.store import Store
from ai_factory.api_recovery_schedule import (
    RecoverySchedule,
    LEASE_SECONDS,
    KEY,
)


class RecoveryScheduleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.now = 1800000000
        self.store = Store(Path(self.tmp.name))
        self.store.clock = lambda: self.now

        self.scheduler = RecoverySchedule(self.store)
        self.block("quota")

    def block(self, reason):
        with self.store.tx() as c:
            self.store.put(c, "api_reason", reason)
            self.store.put(
                c, "api_until", self.now+86400
            )

    def observe(self):
        with self.store.tx() as c:
            return self.scheduler.observe(c, self.now)

    def due(self):
        self.observe()
        self.now += 300

    def claim(self):
        return self.scheduler.claim(enabled=True)

    def test_disabled_by_default(self):
        self.due()
        self.assertIsNone(self.scheduler.claim())

    def test_initial_delay(self):
        self.assertIsNone(self.claim())

    def test_due_probe(self):
        self.due()
        self.assertIsNotNone(self.claim())

    def test_duplicate_claim_denied(self):
        self.due()
        self.assertIsNotNone(self.claim())
        self.assertIsNone(self.claim())

    def test_restart_preserves_lease(self):
        self.due()
        self.assertIsNotNone(self.claim())

        reopened = Store(Path(self.tmp.name))
        reopened.clock = lambda: self.now

        self.assertIsNone(
            RecoverySchedule(reopened).claim(
                enabled=True
            )
        )

    def test_manual_probe(self):
        ticket = self.scheduler.claim(
            enabled=True, manual=True
        )
        self.assertIsNotNone(ticket)

    def test_manual_rate_limit(self):
        ticket = self.scheduler.claim(
            enabled=True, manual=True
        )
        self.scheduler.complete(ticket, "quota")

        self.assertIsNone(
            self.scheduler.claim(
                enabled=True, manual=True
            )
        )

    def test_operator_pause(self):
        self.due()

        with self.store.tx() as c:
            self.store.put(c, "paused", 1)

        self.assertIsNone(self.claim())

    def test_budget_block(self):
        self.block("budget")
        self.assertIsNone(self.claim())

    def test_security_block(self):
        self.block("security")
        self.assertIsNone(self.claim())

    def test_unknown_block(self):
        self.block("unknown")
        self.assertIsNone(self.claim())

    def test_expired_lease_backoff(self):
        self.due()
        self.claim()

        self.now += LEASE_SECONDS

        self.assertIsNone(self.claim())

        state = self.scheduler.snapshot()

        self.assertEqual(state["lease"], "")
        self.assertEqual(
            state["outcome"], "interrupted"
        )
        self.assertGreater(
            state["next_due"], self.now
        )

    def test_success_records_evidence_only(self):
        self.due()
        ticket = self.claim()

        self.assertTrue(
            self.scheduler.complete(ticket, "ready")
        )

        self.assertEqual(
            self.scheduler.snapshot()["outcome"],
            "ready",
        )

        with self.store.tx() as c:
            self.assertTrue(
                self.store.api_blocked(c, self.now)
            )

    def test_completion_idempotent(self):
        self.due()
        ticket = self.claim()

        self.assertTrue(
            self.scheduler.complete(ticket, "quota")
        )
        self.assertFalse(
            self.scheduler.complete(ticket, "quota")
        )

    def test_wrong_lease(self):
        self.due()
        ticket = self.claim()
        ticket["lease"] = "wrong"

        self.assertFalse(
            self.scheduler.complete(ticket, "ready")
        )

    def test_wrong_generation(self):
        self.due()
        ticket = self.claim()
        ticket["generation"] = "wrong"

        self.assertFalse(
            self.scheduler.complete(ticket, "ready")
        )

    def test_changed_reason(self):
        self.due()
        ticket = self.claim()

        self.block("auth")

        self.assertFalse(
            self.scheduler.complete(ticket, "ready")
        )

    def test_expired_evidence(self):
        self.due()
        ticket = self.claim()

        self.now += LEASE_SECONDS

        self.assertFalse(
            self.scheduler.complete(ticket, "ready")
        )

    def test_invalid_outcome(self):
        self.due()
        ticket = self.claim()

        with self.assertRaises(ValueError):
            self.scheduler.complete(
                ticket, "untrusted"
            )

    def test_ambiguous_probe_backoff(self):
        self.due()
        ticket = self.claim()

        self.assertTrue(
            self.scheduler.complete(
                ticket, "ambiguous"
            )
        )

        self.assertIsNone(self.claim())

    def test_corrupt_state_fails_closed(self):
        with self.store.tx() as c:
            self.store.put(c, KEY, "{}")

        with self.assertRaises(ValueError):
            self.claim()

    def test_no_ai_requests(self):
        self.due()
        ticket = self.claim()
        self.scheduler.complete(ticket, "ready")

        count = self.store.read(
            "SELECT count(*) AS n FROM api_requests"
        )[0]["n"]

        self.assertEqual(count, 0)

    def test_open_gate_not_probed(self):
        with self.store.tx() as c:
            self.store.put(c, "api_reason", "")
            self.store.put(c, "api_until", 0)

        self.assertIsNone(self.claim())
