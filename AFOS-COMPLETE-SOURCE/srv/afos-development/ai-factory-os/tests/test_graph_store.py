import tempfile
import unittest

from ai_factory.store import Store
from ai_factory.config import Config
from ai_factory.graph_store import persist_decomposition
from ai_factory.task_graph import GraphLimits


def node(key, dependencies=None):
    return {
        "key": key,
        "title": key,
        "objective": "Build component " + key,
        "acceptance": "Independent component check passes",
        "depends_on": dependencies or []
    }


def plan(*children):
    return {"children": list(children)}


class GraphStoreTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.store = Store(self.tmp.name)

        self.project = self.store.project(
            "Graph fixture",
            "Build a complete application"
        )

        self.root = self.store.submit(
            self.project,
            "Root task",
            "Deliver complete application",
            "work",
            2
        )

    def split(self):
        return persist_decomposition(
            self.store,
            self.root,
            plan(
                node("api", ["database"]),
                node("database")
            )
        )

    def test_graph_persisted_in_separate_hierarchy(self):
        ids = self.split()

        rows = self.store.read(
            "SELECT * FROM task_graph_nodes ORDER BY task_id"
        )

        self.assertEqual(len(rows), 2)

        for row in rows:
            self.assertEqual(row["parent_task_id"], self.root)
            self.assertEqual(row["root_task_id"], self.root)
            self.assertIsNone(
                self.store.task(row["task_id"])["parent"]
            )

        self.assertEqual(
            self.store.task(self.root)["reason"],
            "waiting_children"
        )

    def test_dependency_blocks_execution(self):
        ids = self.split()

        first = self.store.claim()

        self.assertEqual(first["id"], ids["database"])

        self.assertIsNone(self.store.claim())

        self.store.finish(
            first["id"], "blocked", "fixture_failure"
        )

        # Dependent API and root remain unclaimable.
        self.assertIsNone(self.store.claim())

    def test_dependency_execution_and_parent_resume(self):
        ids = self.split()

        first = self.store.claim()

        self.assertEqual(first["id"], ids["database"])

        self.store.finish(
            first["id"], "succeeded", "fixture_verified"
        )

        second = self.store.claim()

        self.assertEqual(second["id"], ids["api"])

        self.store.finish(
            second["id"], "succeeded", "fixture_verified"
        )

        parent = self.store.claim()

        self.assertEqual(parent["id"], self.root)

    def test_recursive_decomposition_survives_restart(self):
        ids = self.split()

        nested = persist_decomposition(
            self.store,
            ids["database"],
            plan(
                node("schema"),
                node("migration", ["schema"])
            )
        )

        reopened = Store(self.tmp.name)

        rows = reopened.read("""
            SELECT * FROM task_graph_nodes
            WHERE task_id=?
        """, (nested["schema"],))

        self.assertEqual(rows[0]["depth"], 2)
        self.assertEqual(rows[0]["root_task_id"], self.root)

        self.assertEqual(
            reopened.claim()["id"],
            nested["schema"]
        )

    def test_invalid_plan_is_atomic(self):
        before = self.store.read("SELECT * FROM tasks")

        with self.assertRaisesRegex(
            ValueError, "dependency_cycle"
        ):
            persist_decomposition(
                self.store,
                self.root,
                plan(
                    node("a", ["b"]),
                    node("b", ["a"])
                )
            )

        self.assertEqual(
            self.store.read("SELECT * FROM tasks"),
            before
        )

        self.assertEqual(
            self.store.read("SELECT * FROM task_graph_nodes"),
            []
        )

    def test_duplicate_decomposition_rejected(self):
        self.split()

        with self.assertRaisesRegex(
            ValueError, "already_decomposed"
        ):
            self.split()

    def test_shared_tree_budget_enforced(self):
        ids = self.split()

        with self.assertRaisesRegex(
            ValueError, "maximum_task_nodes"
        ):
            persist_decomposition(
                self.store,
                ids["database"],
                plan(
                    node("schema"), node("migration")
                ),
                limits=GraphLimits(max_nodes=4)
            )

    def test_open_session_cannot_be_decomposed(self):
        self.store.claim()

        self.store.new_session(self.root)

        with self.assertRaisesRegex(
            ValueError, "open_worker_session"
        ):
            self.split()

    def test_existing_history_preserved(self):
        task = self.store.claim()
        session = self.store.new_session(self.root)

        request = self.store.reserve(
            Config(), self.root, session, "offline_fixture", 10
        )

        self.store.complete_request(
            request, "ok",
            {"input_tokens": 10, "output_tokens": 5}
        )

        self.store.session_end(
            self.root, session,
            "context_rotate", "fixture-checkpoint", ""
        )

        before = self.store.task(self.root)

        requests = self.store.read(
            "SELECT * FROM api_requests"
        )

        sessions = self.store.read(
            "SELECT * FROM sessions"
        )

        self.split()

        after = self.store.task(self.root)

        for key in (
            "id", "attempts", "rotations",
            "stale", "repairs", "started", "last_hash"
        ):
            self.assertEqual(after[key], before[key])

        self.assertEqual(
            self.store.read("SELECT * FROM api_requests"),
            requests
        )

        self.assertEqual(
            self.store.read("SELECT * FROM sessions"),
            sessions
        )


if __name__ == "__main__":
    unittest.main()
