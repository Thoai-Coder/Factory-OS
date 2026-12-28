import json
import tempfile
import unittest
from pathlib import Path
from dataclasses import replace

from ai_factory.store import Store
from ai_factory.recovery_coordinator import (
    RecoveryCoordinator,
    RecoveryPolicy,
)


class CoordinatorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.now = 1800000000
        self.calls = 0

        self.store = Store(
            Path(self.tmp.name),
            clock=lambda: self.now,
        )

        self.block()

        self.policy = RecoveryPolicy(
            enabled=True,
            paid_probe_authorized=True,
            daily_limit=120,
            probe_limit=3,
            emergency_stop=False,
            security_blocked=False,
            approval_pending=False,
        )

        self.transport = self.good_response

        self.coordinator = RecoveryCoordinator(
            self.store,
            "gpt-6.3-astra",
            lambda wire: self.transport(wire),
            lambda: self.policy,
        )

    def block(self):
        with self.store.tx() as c:
            self.store.put(c, "api_reason", "quota")
            self.store.put(
                c, "api_until", self.now+86400
            )

    def good_response(self, wire):
        self.calls += 1
        body = json.loads(wire)

        text = body["input"].split()[-1]

        return 200, json.dumps({
            "status": "completed",
            "model": body["model"],
            "output": [{
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{
                    "type": "output_text",
                    "text": text,
                }],
            }],
            "usage": {
                "input_tokens": 12,
                "output_tokens": 16,
            },
        }).encode()

    def tick(self):
        return self.coordinator.tick(manual=True)

    def blocked(self):
        with self.store.tx() as c:
            return self.store.api_blocked(
                c, self.now
            )

    def ledger(self):
        return self.store.read(
            "SELECT * FROM api_requests ORDER BY id"
        )

    def test_default_denied(self):
        self.policy = RecoveryPolicy()

        self.assertEqual(
            self.tick(), "policy_denied"
        )

        self.assertEqual(self.calls, 0)
        self.assertEqual(len(self.ledger()), 0)

    def test_recovered(self):
        self.assertEqual(
            self.tick(), "recovered"
        )

        self.assertFalse(self.blocked())
        self.assertEqual(self.calls, 1)
        self.assertEqual(len(self.ledger()), 1)
        self.assertEqual(
            self.ledger()[0]["status"], "ok"
        )

    def test_ledger_usage(self):
        self.tick()
        row = self.ledger()[0]

        self.assertEqual(row["input_tokens"], 12)
        self.assertEqual(row["output_tokens"], 16)

    def test_duplicate_tick(self):
        self.tick()
        self.tick()

        self.assertEqual(self.calls, 1)

    def test_initial_schedule_delay(self):
        self.assertEqual(
            self.coordinator.tick(), "not_due"
        )

        self.assertEqual(self.calls, 0)

    def test_scheduled_recovery(self):
        self.coordinator.tick()
        self.now += 300

        self.assertEqual(
            self.coordinator.tick(), "recovered"
        )

    def test_no_paid_authorization(self):
        self.policy = replace(
            self.policy,
            paid_probe_authorized=False,
        )

        self.assertEqual(
            self.tick(), "policy_denied"
        )

        self.assertEqual(self.calls, 0)

    def test_operator_pause(self):
        with self.store.tx() as c:
            self.store.put(c, "paused", 1)

        self.tick()
        self.assertEqual(self.calls, 0)
        self.assertTrue(self.blocked())

    def test_emergency_stop(self):
        self.policy = replace(
            self.policy, emergency_stop=True
        )

        self.assertEqual(
            self.tick(), "policy_denied"
        )

    def test_security_block(self):
        self.policy = replace(
            self.policy, security_blocked=True
        )

        self.assertEqual(
            self.tick(), "policy_denied"
        )

    def test_pending_approval(self):
        self.policy = replace(
            self.policy, approval_pending=True
        )

        self.assertEqual(
            self.tick(), "policy_denied"
        )

    def test_quota_failure(self):
        self.transport = lambda wire: (
            429,
            b'{"error":{"code":"insufficient_quota"}}',
        )

        self.assertEqual(self.tick(), "quota")
        self.assertTrue(self.blocked())

    def test_auth_failure(self):
        self.transport = lambda wire: (401, b"{}")

        self.assertEqual(self.tick(), "auth")
        self.assertTrue(self.blocked())

    def test_rate_limit(self):
        self.transport = lambda wire: (429, b"{}")

        self.assertEqual(self.tick(), "rate_limit")
        self.assertTrue(self.blocked())

    def test_models_list_not_enough(self):
        self.transport = lambda wire: (
            200,
            b'{"data":[{"id":"gpt-6.3-astra"}]}',
        )

        self.assertEqual(
            self.tick(), "model_unverified"
        )

        self.assertTrue(self.blocked())

    def test_transport_failure(self):
        def fail(wire):
            raise TimeoutError("private details")

        self.transport = fail

        self.assertEqual(self.tick(), "ambiguous")
        self.assertTrue(self.blocked())

        self.assertEqual(
            self.ledger()[0]["status"],
            "ambiguous",
        )

    def test_new_incident_during_probe(self):
        def changed(wire):
            result = self.good_response(wire)
            self.block()
            return result

        self.transport = changed

        self.assertEqual(
            self.tick(), "block_changed"
        )

        self.assertTrue(self.blocked())

    def test_pause_during_probe(self):
        def changed(wire):
            result = self.good_response(wire)

            with self.store.tx() as c:
                self.store.put(c, "paused", 1)

            return result

        self.transport = changed

        self.assertEqual(
            self.tick(), "operator_stop"
        )

        self.assertTrue(self.blocked())

    def test_policy_revoked_during_probe(self):
        def changed(wire):
            result = self.good_response(wire)

            self.policy = replace(
                self.policy,
                paid_probe_authorized=False,
            )

            return result

        self.transport = changed

        self.assertEqual(
            self.tick(), "policy_changed"
        )

        self.assertTrue(self.blocked())

    def test_expired_probe(self):
        def delayed(wire):
            result = self.good_response(wire)
            self.now += 181
            return result

        self.transport = delayed

        self.assertEqual(
            self.tick(), "lease_invalid"
        )

        self.assertTrue(self.blocked())

    def test_daily_budget_exhausted(self):
        with self.store.tx() as c:
            c.execute(
                "INSERT INTO api_requests("
                "purpose,started,request_bytes"
                ") VALUES('work',?,100)",
                (self.now,),
            )

        self.policy = replace(
            self.policy, daily_limit=1
        )

        self.assertEqual(
            self.tick(), "reservation_denied"
        )

        self.assertEqual(self.calls, 0)

    def test_recovery_notification(self):
        self.tick()

        rows = self.store.read(
            """
            SELECT o.id FROM outbox o
            JOIN events e ON e.id=o.event_id
            WHERE e.kind='api_recovered'
            AND o.sent IS NULL
            """
        )

        self.assertEqual(len(rows), 1)

    def test_no_task_created(self):
        self.tick()

        self.assertEqual(
            len(self.store.read("SELECT * FROM tasks")),
            0,
        )

    def test_invalid_policy(self):
        self.policy = replace(
            self.policy, enabled="yes"
        )

        self.assertEqual(
            self.tick(), "policy_denied"
        )

        self.assertEqual(self.calls, 0)
