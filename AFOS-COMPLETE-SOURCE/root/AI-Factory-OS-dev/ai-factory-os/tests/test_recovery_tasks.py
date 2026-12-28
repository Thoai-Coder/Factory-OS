import tempfile
import unittest
from pathlib import Path

from ai_factory.store import Store
from ai_factory.recovery_tasks import resume_eligible_tasks


class RecoveryTasksTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name))
        self.project = self.store.project(
            "Recovery project",
            "Verify recovery eligibility"
        )

    def task(
        self,
        reason="quota",
        status="blocked",
        attempts=1,
        allowance=3,
        desired="",
    ):
        task_id = self.store.submit(
            self.project,
            "Recovery test",
            "Verify task state preservation",
            "work",
            allowance,
        )

        with self.store.tx() as c:
            c.execute("""
                UPDATE tasks
                SET status=?,reason=?,attempts=?,
                    desired=?,rotations=2,stale=1
                WHERE id=?
            """, (
                status, reason, attempts,
                desired, task_id,
            ))

        return task_id

    def resume(self):
        with self.store.tx() as c:
            return resume_eligible_tasks(
                self.store, c, self.store.clock()
            )

    def test_quota_recovery(self):
        task_id = self.task()
        self.assertEqual(self.resume(), [task_id])
        self.assertEqual(
            self.store.task(task_id)["status"],
            "queued"
        )

    def test_auth_recovery(self):
        task_id = self.task(reason="auth")
        self.assertEqual(self.resume(), [task_id])

    def test_preserve_history(self):
        task_id = self.task()
        before = self.store.task(task_id)
        self.resume()
        after = self.store.task(task_id)

        for key in (
            "id", "attempts", "allowance",
            "rotations", "repairs", "stale",
            "last_hash", "created", "started",
        ):
            self.assertEqual(before[key], after[key])

    def test_exhausted_attempts(self):
        task_id = self.task(attempts=3)
        self.assertEqual(self.resume(), [])
        self.assertEqual(
            self.store.task(task_id)["status"],
            "blocked"
        )

    def test_verification_failure(self):
        self.task(reason="verification_failed")
        self.assertEqual(self.resume(), [])

    def test_security_failure(self):
        self.task(reason="secret_export_denied")
        self.assertEqual(self.resume(), [])

    def test_budget_failure(self):
        self.task(reason="task_request_limit")
        self.assertEqual(self.resume(), [])

    def test_operator_paused_task(self):
        self.task(status="paused")
        self.assertEqual(self.resume(), [])

    def test_cancelled_task(self):
        self.task(status="cancelled")
        self.assertEqual(self.resume(), [])

    def test_pending_cancel(self):
        self.task(desired="cancel")
        self.assertEqual(self.resume(), [])

    def test_pending_approval(self):
        self.task(status="waiting_approval")
        self.assertEqual(self.resume(), [])

    def test_global_pause(self):
        self.task()
        with self.store.tx() as c:
            self.store.put(c, "paused", 1)
        self.assertEqual(self.resume(), [])

    def test_api_still_blocked(self):
        self.task()
        with self.store.tx() as c:
            self.store.put(c, "api_reason", "quota")
        self.assertEqual(self.resume(), [])

    def test_inactive_project(self):
        self.task()
        with self.store.tx() as c:
            c.execute(
                "UPDATE projects SET active=0 WHERE id=?",
                (self.project,)
            )
        self.assertEqual(self.resume(), [])

    def test_idempotence(self):
        task_id = self.task()
        self.assertEqual(self.resume(), [task_id])
        self.assertEqual(self.resume(), [])

    def test_api_ledger_unchanged(self):
        self.task()
        before = self.store.read(
            "SELECT * FROM api_requests"
        )
        self.resume()
        self.assertEqual(
            self.store.read("SELECT * FROM api_requests"),
            before
        )

    def test_transaction_rollback(self):
        task_id = self.task()

        with self.assertRaises(RuntimeError):
            with self.store.tx() as c:
                resume_eligible_tasks(
                    self.store, c, self.store.clock()
                )
                raise RuntimeError("simulated_failure")

        self.assertEqual(
            self.store.task(task_id)["status"],
            "blocked"
        )

    def test_api_wait_unchanged(self):
        task_id = self.task(status="api_wait")
        self.assertEqual(self.resume(), [])
        self.assertEqual(
            self.store.task(task_id)["status"],
            "api_wait"
        )


if __name__ == "__main__":
    unittest.main()
