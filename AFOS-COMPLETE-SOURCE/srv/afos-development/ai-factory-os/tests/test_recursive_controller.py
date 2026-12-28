"""End-to-end recursive Controller fixtures without external APIs."""

import tempfile
import unittest

from ai_factory.config import Config
from ai_factory.store import Store
from ai_factory.provider import MockAI
from ai_factory.runner import Result
from ai_factory.controller import Controller
from ai_factory.graph_store import (
    persist_decomposition,
    task_elapsed_seconds
)


class Clock:
    def __init__(self):
        self.now = 100000

    def __call__(self):
        return self.now


def node(key, depends_on=None):
    return {
        "key": key,
        "title": key,
        "objective": "Build " + key,
        "acceptance": key + " tests pass",
        "depends_on": depends_on or []
    }


class RecursiveRunner:
    def __init__(self, store):
        self.store = store
        self.executions = []
        self.verifications = []

    def execute(self, task, session, workspace, prompt):
        self.executions.append(task["title"])

        if task.get("_allow_decomposition"):
            if task["title"] == "Root":
                return Result(
                    "ok", "decompose", "Split project",
                    decomposition={
                        "children": [
                            node("database"),
                            node("api", ["database"])
                        ]
                    }
                )

            if task["title"] == "database":
                return Result(
                    "ok", "decompose", "Split database",
                    decomposition={
                        "children": [
                            node("schema"),
                            node("migration", ["schema"])
                        ]
                    }
                )

        requirements = {
            "schema": [],
            "migration": ["schema"],
            "database": ["schema", "migration"],
            "api": ["database"],
            "Root": ["database", "api"]
        }

        for key in requirements[task["title"]]:
            if not (workspace / (key + ".txt")).exists():
                raise AssertionError("dependency_missing")

        (workspace / (task["title"] + ".txt")).write_text(
            "fixture completed",
            encoding="utf-8"
        )

        return Result("ok", "done", "Fixture completed")

    def verify(self, task, workspace):
        self.verifications.append(task["title"])

        return (
            (workspace / (task["title"] + ".txt")).exists(),
            "unittest_passed=1"
        )


class RecursiveControllerTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.clock = Clock()

        self.store = Store(
            self.tmp.name,
            self.clock
        )

        self.cfg = Config(
            max_attempts=2,
            max_sessions=10,
            max_task_seconds=60,
            auto_backup=False
        )

        self.project = self.store.project(
            "Recursive fixture",
            "Complete recursive graph integration"
        )

        self.root = self.store.submit(
            self.project,
            "Root",
            "Build complete application",
            "work",
            2
        )

        with self.store.tx() as c:
            self.store.put(
                c, "adaptive_decomposition", 1
            )

        self.runner = RecursiveRunner(self.store)

        self.controller = Controller(
            self.cfg,
            self.store,
            MockAI(),
            self.runner
        )

    def test_complete_recursive_lifecycle(self):
        for _ in range(7):
            self.controller.tick()

        tasks = self.store.read(
            "SELECT * FROM tasks ORDER BY id"
        )

        self.assertEqual(len(tasks), 5)

        self.assertTrue(all(
            task["status"] == "succeeded"
            for task in tasks
        ))

        self.assertEqual(
            self.runner.executions,
            [
                "Root",
                "database",
                "schema",
                "migration",
                "database",
                "api",
                "Root"
            ]
        )

        self.assertEqual(
            self.runner.verifications,
            [
                "schema",
                "migration",
                "database",
                "api",
                "Root"
            ]
        )

        self.assertEqual(
            len(self.store.read(
                "SELECT * FROM api_requests"
            )),
            0
        )

    def test_parent_wait_does_not_consume_execution_time(self):
        self.controller.tick()

        self.clock.now += 3600

        self.assertLess(
            task_elapsed_seconds(
                self.store,
                self.store.task(self.root)
            ),
            60
        )

        for _ in range(6):
            self.controller.tick()

        self.assertEqual(
            self.store.task(self.root)["status"],
            "succeeded"
        )

    def test_integration_preserves_parent_attempt_history(self):
        for _ in range(7):
            self.controller.tick()

        parent = self.store.task(self.root)

        self.assertEqual(parent["attempts"], 2)
        self.assertEqual(parent["rotations"], 2)

        sessions = self.store.read("""
            SELECT * FROM sessions
            WHERE task_id=?
        """, (self.root,))

        self.assertEqual(len(sessions), 2)

    def test_cancel_parent_cancels_pending_children(self):
        self.controller.tick()

        self.store.control("cancel", self.root)

        tasks = self.store.read(
            "SELECT status FROM tasks"
        )

        self.assertTrue(all(
            row["status"] == "cancelled"
            for row in tasks
        ))

    def test_pause_parent_signals_running_child(self):
        self.controller.tick()

        child = self.store.claim()

        self.store.control("pause", self.root)

        self.assertEqual(
            self.store.task(child["id"])["desired"],
            "pause"
        )

        self.assertFalse(
            self.store.may_continue(child["id"])
        )

    def test_cancel_parent_signals_running_child(self):
        self.controller.tick()

        child = self.store.claim()

        self.store.control("cancel", self.root)

        self.assertEqual(
            self.store.task(child["id"])["desired"],
            "cancel"
        )

        self.assertFalse(
            self.store.may_continue(child["id"])
        )


if __name__ == "__main__":
    unittest.main()
