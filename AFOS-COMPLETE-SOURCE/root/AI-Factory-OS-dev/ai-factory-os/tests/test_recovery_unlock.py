import tempfile
import unittest

from ai_factory.store import Store
from ai_factory.recovery_unlock import (
    LOCKS,
    CONFIRMATIONS,
    unlock_recovery,
)


class RecoveryUnlockTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.store = Store(
            self.tmp.name,
            clock=lambda: 1800000000,
        )

        with self.store.tx() as c:
            self.store.put(c, "paused", 1)

            for key in LOCKS.values():
                self.store.put(c, key, 1)

            self.store.put(c, "api_reason", "quota")
            self.store.put(c, "api_until", 0)

    def unlock(self, lock="security", **extra):
        options = {
            "authorized": True,
            "reviewed": True,
            "confirmation": CONFIRMATIONS.get(lock, ""),
        }
        options.update(extra)

        return unlock_recovery(
            self.store, lock, **options
        )

    def state(self, lock):
        return self.store.setting(LOCKS[lock])

    def task(self):
        project = self.store.project(
            "Unlock test", "Offline verification"
        )

        return self.store.submit(
            project,
            "Test task",
            "Verify unlock policy",
            "work",
            3,
        )

    def test_default_denied(self):
        self.assertEqual(
            unlock_recovery(self.store, "security"),
            (False, "unauthorized"),
        )

    def test_unauthorized_denied(self):
        self.assertEqual(
            self.unlock(authorized=False),
            (False, "unauthorized"),
        )
        self.assertEqual(self.state("security"), "1")

    def test_non_boolean_authorization_denied(self):
        self.assertEqual(
            self.unlock(authorized=1),
            (False, "unauthorized"),
        )

    def test_review_required(self):
        self.assertEqual(
            self.unlock(reviewed=False),
            (False, "review_required"),
        )

    def test_non_boolean_review_denied(self):
        self.assertEqual(
            self.unlock(reviewed="yes"),
            (False, "review_required"),
        )

    def test_confirmation_required(self):
        self.assertEqual(
            self.unlock(confirmation=""),
            (False, "confirmation_required"),
        )

    def test_wrong_confirmation(self):
        self.assertEqual(
            self.unlock(
                confirmation=CONFIRMATIONS["emergency"]
            ),
            (False, "confirmation_required"),
        )

    def test_unknown_lock(self):
        self.assertEqual(
            self.unlock("unknown"),
            (False, "invalid_lock"),
        )

    def test_invalid_lock_type(self):
        self.assertEqual(
            unlock_recovery(
                self.store,
                [],
                authorized=True,
                reviewed=True,
            ),
            (False, "invalid_lock"),
        )

    def test_pause_required(self):
        with self.store.tx() as c:
            self.store.put(c, "paused", 0)

        self.assertEqual(
            self.unlock(),
            (False, "pause_required"),
        )

    def test_security_unlock(self):
        self.assertEqual(
            self.unlock("security"),
            (True, "unlocked"),
        )
        self.assertEqual(self.state("security"), "0")

    def test_emergency_unlock(self):
        self.assertEqual(
            self.unlock("emergency"),
            (True, "unlocked"),
        )
        self.assertEqual(self.state("emergency"), "0")

    def test_approval_unlock(self):
        self.assertEqual(
            self.unlock("approval"),
            (True, "unlocked"),
        )
        self.assertEqual(self.state("approval"), "0")

    def test_other_locks_preserved(self):
        self.unlock("security")

        self.assertEqual(self.state("emergency"), "1")
        self.assertEqual(self.state("approval"), "1")

    def test_global_pause_preserved(self):
        self.unlock("security")

        self.assertEqual(
            self.store.setting("paused"), "1"
        )

    def test_api_gate_preserved(self):
        self.unlock("security")

        with self.store.tx() as c:
            self.assertTrue(
                self.store.api_blocked(c, 1800000000)
            )

    def test_running_task_denied(self):
        task = self.task()

        with self.store.tx() as c:
            c.execute(
                "UPDATE tasks SET status='running' "
                "WHERE id=?",
                (task,),
            )

        self.assertEqual(
            self.unlock(),
            (False, "running_task"),
        )

    def test_waiting_approval_denied(self):
        task = self.task()

        with self.store.tx() as c:
            c.execute(
                "UPDATE tasks "
                "SET status='waiting_approval' "
                "WHERE id=?",
                (task,),
            )

        self.assertEqual(
            self.unlock(),
            (False, "pending_approval"),
        )

    def test_reserved_api_denied(self):
        with self.store.tx() as c:
            c.execute("""
                INSERT INTO api_requests(
                    task_id,session_id,purpose,
                    started,request_bytes
                )
                VALUES(NULL,NULL,?,?,?)
            """, (
                "recovery_probe",
                1800000000,
                128,
            ))

        self.assertEqual(
            self.unlock(),
            (False, "pending_api_request"),
        )

    def test_invalid_state_denied(self):
        with self.store.tx() as c:
            self.store.put(c, LOCKS["security"], "bad")

        self.assertEqual(
            self.unlock(),
            (False, "invalid_lock_state"),
        )

    def test_idempotent_unlock(self):
        self.unlock()

        self.assertEqual(
            self.unlock(),
            (True, "already_unlocked"),
        )

        rows = self.store.read(
            "SELECT * FROM events "
            "WHERE kind='recovery_lock_reviewed'"
        )

        self.assertEqual(len(rows), 1)

    def test_restart_preserves_unlock(self):
        self.unlock()

        reopened = Store(self.tmp.name)
        reopened.recover()

        self.assertEqual(
            reopened.setting(LOCKS["security"]),
            "0",
        )

    def test_attempt_history_preserved(self):
        task = self.task()
        before = self.store.task(task)

        self.unlock()

        after = self.store.task(task)

        self.assertEqual(
            before["attempts"], after["attempts"]
        )
        self.assertEqual(
            before["allowance"], after["allowance"]
        )
        self.assertEqual(
            before["status"], after["status"]
        )

    def test_no_api_requests_created(self):
        self.unlock()

        self.assertEqual(
            self.store.read(
                "SELECT COUNT(*) AS n FROM api_requests"
            )[0]["n"],
            0,
        )


if __name__ == "__main__":
    unittest.main()
