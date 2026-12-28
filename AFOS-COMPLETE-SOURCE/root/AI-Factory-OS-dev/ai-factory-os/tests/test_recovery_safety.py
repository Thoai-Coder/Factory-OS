import tempfile
import unittest

from ai_factory.store import Store
from ai_factory.recovery_safety import (
    SECURITY_REASONS,
    SECURITY_KEY,
    record_security_failure,
    recovery_locks,
)


class RecoverySafetyTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.store = Store(
            self.tmp.name,
            clock=lambda: 1800000000,
        )

        with self.store.tx() as c:
            for key in (
                "recovery:emergency_stop",
                SECURITY_KEY,
                "recovery:approval_pending",
            ):
                self.store.put(c, key, 0)

    def record(self, reason):
        with self.store.tx() as c:
            return record_security_failure(
                self.store, c, None, reason
            )

    def locks(self):
        with self.store.tx() as c:
            return recovery_locks(self.store, c)

    def events(self):
        return self.store.read(
            "SELECT * FROM events "
            "WHERE kind='security_violation'"
        )

    def task(self):
        project = self.store.project(
            "Safety test", "Offline verification"
        )

        task = self.store.submit(
            project,
            "Test task",
            "Verify safety controls",
            "work",
            3,
        )

        claimed = self.store.claim()

        self.assertIsNotNone(claimed)
        self.assertEqual(claimed["id"], task)

        return task

    def test_all_security_reasons(self):
        for reason in SECURITY_REASONS:
            with self.subTest(reason=reason):
                with self.store.tx() as c:
                    self.store.put(c, SECURITY_KEY, 0)

                self.assertTrue(self.record(reason))
                self.assertTrue(
                    self.locks()["security_blocked"]
                )

    def test_secret_export_locks(self):
        self.record("secret_export_denied")
        self.assertTrue(
            self.locks()["security_blocked"]
        )

    def test_source_export_locks(self):
        self.record("source_export_denied")
        self.assertTrue(
            self.locks()["security_blocked"]
        )

    def test_normal_error_does_not_lock(self):
        self.assertFalse(
            self.record("verification_failed")
        )
        self.assertFalse(
            self.locks()["security_blocked"]
        )

    def test_quota_does_not_lock_security(self):
        self.assertFalse(self.record("quota"))
        self.assertFalse(
            self.locks()["security_blocked"]
        )

    def test_unknown_reason(self):
        self.assertFalse(self.record("unknown"))
        self.assertEqual(self.events(), [])

    def test_invalid_reason(self):
        self.assertFalse(self.record(None))
        self.assertFalse(self.record([]))

    def test_alert_created(self):
        self.record("security_violation")
        self.assertEqual(len(self.events()), 1)

    def test_duplicate_alert_suppressed(self):
        self.record("security_violation")
        self.record("secret_export_denied")
        self.assertEqual(len(self.events()), 1)

    def test_alert_contains_no_raw_reason(self):
        self.record("secret_export_denied")
        self.assertNotIn(
            "secret_export_denied",
            self.events()[0]["message"],
        )

    def test_restart_preserves_security(self):
        self.record("security_violation")

        reopened = Store(self.tmp.name)
        reopened.recover()

        self.assertEqual(
            reopened.setting(SECURITY_KEY), "1"
        )

    def test_resume_does_not_unlock_security(self):
        self.record("security_violation")

        with self.store.tx() as c:
            self.store.control_in_tx(c, "resume")

        self.assertTrue(
            self.locks()["security_blocked"]
        )

    def test_transaction_rollback(self):
        with self.assertRaises(RuntimeError):
            with self.store.tx() as c:
                record_security_failure(
                    self.store, c, None,
                    "security_violation",
                )
                raise RuntimeError("rollback")

        self.assertFalse(
            self.locks()["security_blocked"]
        )
        self.assertEqual(self.events(), [])

    def test_finish_locks_security(self):
        task = self.task()

        self.store.finish(
            task, "blocked", "secret_export_denied"
        )

        self.assertTrue(
            self.locks()["security_blocked"]
        )

        self.assertEqual(
            self.store.task(task)["status"],
            "blocked",
        )

    def test_finish_preserves_attempts(self):
        task = self.task()
        before = self.store.task(task)

        self.store.finish(
            task, "blocked", "workspace_integrity"
        )

        after = self.store.task(task)

        self.assertEqual(
            before["attempts"], after["attempts"]
        )
        self.assertEqual(
            before["allowance"], after["allowance"]
        )

    def test_normal_finish_does_not_lock(self):
        task = self.task()

        self.store.finish(
            task, "blocked", "verification_failed"
        )

        self.assertFalse(
            self.locks()["security_blocked"]
        )

    def test_waiting_approval_detected(self):
        task = self.task()

        self.store.finish(
            task, "waiting_approval",
            "owner_action_required",
        )

        self.assertTrue(
            self.locks()["approval_pending"]
        )

    def test_missing_settings_fail_closed(self):
        with tempfile.TemporaryDirectory() as root:
            store = Store(root)

            with store.tx() as c:
                locks = recovery_locks(store, c)

            self.assertTrue(all(locks.values()))

    def test_emergency_lock_independent(self):
        with self.store.tx() as c:
            self.store.control_in_tx(c, "stopall")

        self.assertTrue(
            self.locks()["emergency_stop"]
        )

    def test_no_api_requests_created(self):
        self.record("security_violation")

        self.assertEqual(
            self.store.read(
                "SELECT COUNT(*) AS n FROM api_requests"
            )[0]["n"],
            0,
        )


if __name__ == "__main__":
    unittest.main()
