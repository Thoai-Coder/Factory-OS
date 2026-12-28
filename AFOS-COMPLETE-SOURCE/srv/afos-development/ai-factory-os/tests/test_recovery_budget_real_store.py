import tempfile
import unittest

from ai_factory.store import Store
from ai_factory.recovery_task_budget import (
    standalone_task,
    task_budget_available,
    recovery_task_allowed,
)


class RecoveryBudgetRealStoreTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.now = 1800000000

        self.store = Store(
            self.tmp.name,
            clock=lambda: self.now,
        )

        project = self.store.project(
            "Recovery integration",
            "Offline verification",
        )

        self.task = self.store.submit(
            project,
            "Recovery test",
            "Verify real database compatibility",
            "work",
            3,
        )

    def reserve_fixture(self, task_id):
        with self.store.tx() as c:
            c.execute("""
                INSERT INTO api_requests(
                    task_id, session_id, purpose,
                    started, request_bytes
                )
                VALUES(?,NULL,?,?,?)
            """, (
                task_id,
                "plan",
                self.now,
                128,
            ))

    def test_real_store_standalone(self):
        with self.store.tx() as c:
            self.assertTrue(
                standalone_task(c, self.task)
            )

    def test_real_store_budget(self):
        with self.store.tx() as c:
            self.assertTrue(
                task_budget_available(
                    c, self.task, 3, 10, self.now
                )
            )

    def test_real_store_combined_admission(self):
        with self.store.tx() as c:
            self.assertTrue(
                recovery_task_allowed(
                    c, self.task, 3, 10, self.now
                )
            )

    def test_real_store_task_limit(self):
        self.reserve_fixture(self.task)

        with self.store.tx() as c:
            self.assertFalse(
                recovery_task_allowed(
                    c, self.task, 1, 10, self.now
                )
            )

    def test_real_store_daily_limit(self):
        self.reserve_fixture(None)

        with self.store.tx() as c:
            self.assertFalse(
                recovery_task_allowed(
                    c, self.task, 3, 1, self.now
                )
            )

    def test_real_store_ambiguous_accounting(self):
        self.reserve_fixture(self.task)
        self.store.recover()

        with self.store.tx() as c:
            self.assertFalse(
                task_budget_available(
                    c, self.task, 1, 10, self.now
                )
            )

    def test_real_store_missing_budget(self):
        with self.store.tx() as c:
            self.assertFalse(
                recovery_task_allowed(
                    c, self.task, None, 10, self.now
                )
            )

    def test_real_store_history_preserved(self):
        self.reserve_fixture(self.task)

        before = self.store.read(
            "SELECT * FROM api_requests"
        )

        with self.store.tx() as c:
            recovery_task_allowed(
                c, self.task, 3, 10, self.now
            )

        after = self.store.read(
            "SELECT * FROM api_requests"
        )

        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
