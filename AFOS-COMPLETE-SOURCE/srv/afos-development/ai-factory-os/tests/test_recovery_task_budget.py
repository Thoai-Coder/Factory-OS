import sqlite3
import unittest

from ai_factory.recovery_task_budget import (
    task_budget_available,
    standalone_task,
    recovery_task_allowed,
)


class RecoveryTaskBudgetTests(unittest.TestCase):

    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)

        self.now = 1800000000

        self.conn.executescript("""
            CREATE TABLE api_requests(
                task_id INTEGER,
                started REAL,
                status TEXT
            );

            CREATE TABLE task_graph_nodes(
                task_id INTEGER,
                parent_task_id INTEGER
            );

            CREATE TABLE task_graph_dependencies(
                task_id INTEGER,
                requires_task_id INTEGER
            );
        """)

    def add(self, task=1, status="ok", when=None):
        self.conn.execute(
            "INSERT INTO api_requests VALUES(?,?,?)",
            (
                task,
                self.now if when is None else when,
                status,
            ),
        )

    def allowed(self, task_limit=3, daily_limit=10):
        return recovery_task_allowed(
            self.conn, 1,
            task_limit, daily_limit, self.now
        )

    def test_empty_ledger(self):
        self.assertTrue(self.allowed())

    def test_below_task_limit(self):
        self.add()
        self.add()
        self.assertTrue(self.allowed())

    def test_task_limit_reached(self):
        for _ in range(3):
            self.add()
        self.assertFalse(self.allowed())

    def test_daily_limit_reached(self):
        for _ in range(10):
            self.add(task=2)
        self.assertFalse(self.allowed())

    def test_other_task_not_counted_as_task_usage(self):
        self.add(task=2)
        self.add(task=2)
        self.add(task=2)
        self.assertTrue(self.allowed())

    def test_ambiguous_request_counted(self):
        self.add(status="ambiguous")
        self.assertFalse(self.allowed(task_limit=1))

    def test_reserved_request_counted(self):
        self.add(status="reserved")
        self.assertFalse(self.allowed(task_limit=1))

    def test_failed_request_counted(self):
        self.add(status="quota")
        self.assertFalse(self.allowed(task_limit=1))

    def test_cancelled_request_counted(self):
        self.add(status="cancelled")
        self.assertFalse(self.allowed(task_limit=1))

    def test_previous_day_task_usage_preserved(self):
        self.add(when=self.now-86400)
        self.assertFalse(self.allowed(task_limit=1))

    def test_previous_day_other_task(self):
        self.add(task=2, when=self.now-86400)
        self.assertTrue(self.allowed(daily_limit=1))

    def test_probe_counts_in_daily_budget(self):
        self.add(task=None)
        self.assertFalse(self.allowed(daily_limit=1))

    def test_missing_task_limit_denied(self):
        self.assertFalse(self.allowed(task_limit=None))

    def test_missing_daily_limit_denied(self):
        self.assertFalse(self.allowed(daily_limit=None))

    def test_invalid_limits_denied(self):
        for value in (0, -1, True, "3", 3.0):
            with self.subTest(value=value):
                self.assertFalse(
                    self.allowed(task_limit=value)
                )
                self.assertFalse(
                    self.allowed(daily_limit=value)
                )

    def test_graph_child_denied(self):
        self.conn.execute(
            "INSERT INTO task_graph_nodes VALUES(1,2)"
        )
        self.assertFalse(self.allowed())

    def test_graph_parent_denied(self):
        self.conn.execute(
            "INSERT INTO task_graph_nodes VALUES(2,1)"
        )
        self.assertFalse(self.allowed())

    def test_dependency_denied(self):
        self.conn.execute(
            "INSERT INTO task_graph_dependencies "
            "VALUES(1,2)"
        )
        self.assertFalse(self.allowed())

    def test_prerequisite_denied(self):
        self.conn.execute(
            "INSERT INTO task_graph_dependencies "
            "VALUES(2,1)"
        )
        self.assertFalse(self.allowed())

    def test_unrelated_graph_allowed(self):
        self.conn.execute(
            "INSERT INTO task_graph_nodes VALUES(2,3)"
        )
        self.assertTrue(self.allowed())

    def test_invalid_task_id(self):
        for value in (0, -1, True, None, "1"):
            self.assertFalse(
                standalone_task(self.conn, value)
            )
            self.assertFalse(
                task_budget_available(
                    self.conn, value, 3, 10, self.now
                )
            )

    def test_ledger_unchanged(self):
        self.add()
        before = self.conn.execute(
            "SELECT * FROM api_requests"
        ).fetchall()

        self.allowed()
        self.allowed()

        after = self.conn.execute(
            "SELECT * FROM api_requests"
        ).fetchall()

        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
