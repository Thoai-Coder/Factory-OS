"""Offline graph failure and recovery tests."""

import tempfile
import unittest

from ai_factory.store import Store
from ai_factory.graph_store import (
    persist_decomposition,
    reconcile_graph
)


def node(key, dependencies=None):
    return {
        "key": key,
        "title": key,
        "objective": "Implement " + key,
        "acceptance": "Independent tests pass",
        "depends_on": dependencies or []
    }


class GraphReconciliationTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.store = Store(self.tmp.name)

        self.project = self.store.project(
            "Graph recovery",
            "Complete graph recovery fixture"
        )

        self.root = self.store.submit(
            self.project,
            "Root",
            "Complete application",
            "work", 2
        )

        self.ids = persist_decomposition(
            self.store,
            self.root,
            {"children": [
                node("database"),
                node("api", ["database"]),
                node("independent")
            ]}
        )

    def fail_database(self):
        task = self.store.claim()

        self.assertEqual(task["id"], self.ids["database"])

        self.store.finish(
            task["id"], "blocked", "fixture_failure"
        )

        reconcile_graph(self.store)

    def test_failure_propagates_to_dependents(self):
        self.fail_database()

        self.assertEqual(
            self.store.task(self.ids["api"])["reason"],
            "graph_dependency_blocked"
        )

        self.assertEqual(
            self.store.task(self.root)["reason"],
            "graph_child_blocked"
        )

    def test_independent_branch_can_continue(self):
        self.fail_database()

        task = self.store.claim()

        self.assertEqual(
            task["id"], self.ids["independent"]
        )

    def test_recovered_dependency_releases_waiter(self):
        self.fail_database()

        # Trusted offline recovery fixture.
        with self.store.tx() as c:
            c.execute("""
                UPDATE tasks SET status='succeeded'
                WHERE id=?
            """, (self.ids["database"],))

        reconcile_graph(self.store)

        self.assertEqual(
            self.store.task(self.ids["api"])["status"],
            "queued"
        )

        self.assertNotEqual(
            self.store.task(self.root)["status"],
            "succeeded"
        )

    def test_reconciliation_is_idempotent(self):
        self.fail_database()

        self.assertEqual(
            reconcile_graph(self.store), 0
        )

    def test_reconciliation_survives_restart(self):
        self.fail_database()

        reopened = Store(self.tmp.name)

        self.assertEqual(
            reconcile_graph(reopened), 0
        )

        self.assertEqual(
            reopened.task(self.root)["status"],
            "blocked"
        )

    def test_paused_ancestor_prevents_claim(self):
        with self.store.tx() as c:
            c.execute("""
                UPDATE tasks SET status='paused'
                WHERE id=?
            """, (self.root,))

        self.assertIsNone(self.store.claim())

    def test_cancelled_ancestor_prevents_claim(self):
        with self.store.tx() as c:
            c.execute("""
                UPDATE tasks SET status='cancelled'
                WHERE id=?
            """, (self.root,))

        self.assertIsNone(self.store.claim())

    def test_nested_ancestor_pause(self):
        persist_decomposition(
            self.store,
            self.ids["database"],
            {"children": [
                node("schema"),
                node("migration", ["schema"])
            ]}
        )

        with self.store.tx() as c:
            c.execute("""
                UPDATE tasks SET status='paused'
                WHERE id=?
            """, (self.root,))

        self.assertIsNone(self.store.claim())

    def test_global_pause_preserves_graph(self):
        with self.store.tx() as c:
            self.store.put(c, "paused", 1)

        before = self.store.read(
            "SELECT * FROM tasks ORDER BY id"
        )

        self.assertEqual(
            reconcile_graph(self.store), 0
        )

        self.assertEqual(
            before,
            self.store.read(
                "SELECT * FROM tasks ORDER BY id"
            )
        )


if __name__ == "__main__":
    unittest.main()
