"""Offline tests for task-scoped adaptive decomposition."""

import tempfile
import unittest

from ai_factory.config import Config
from ai_factory.store import Store
from ai_factory.runner import Result
from ai_factory.controller import Controller


def node(key, dependencies=None):
    return {
        "key": key,
        "title": key,
        "objective": "Implement " + key,
        "acceptance": key + " regression passes",
        "depends_on": dependencies or []
    }


class StalledRunner:
    def execute(self, task, session, workspace, prompt):
        return Result("context_rotate")

    def verify(self, task, workspace):
        raise AssertionError(
            "verification not expected"
        )


class FixturePlanner:
    def __init__(self, cfg, store, valid=True):
        self.cfg = cfg
        self.store = store
        self.valid = valid
        self.calls = 0

    def decide(self, prompt, *, task=None):
        self.calls += 1

        request = self.store.reserve(
            self.cfg,
            task,
            None,
            "offline_fixture",
            10
        )

        self.store.complete_request(
            request,
            "ok",
            {
                "input_tokens": 10,
                "output_tokens": 5
            }
        )

        if not self.valid:
            return {"action": "none"}

        return {
            "action": "decompose",
            "children": [
                node("first"),
                node("second", ["first"])
            ]
        }


class AdaptiveDecompositionTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.store = Store(self.tmp.name)
        self.cfg = Config(max_sessions=10)

        project = self.store.project(
            "Adaptive fixture",
            "Build independent components"
        )

        self.task_id = self.store.submit(
            project,
            "Root",
            "Complete the full application",
            "work",
            2
        )

        with self.store.tx() as c:
            self.store.put(
                c, "adaptive_decomposition", 1
            )

    def controller(self, valid=True):
        planner = FixturePlanner(
            self.cfg, self.store, valid
        )

        controller = Controller(
            self.cfg,
            self.store,
            planner,
            StalledRunner()
        )

        return controller, planner

    def test_context_failure_triggers_decomposition(self):
        controller, planner = self.controller()

        controller.tick()

        self.assertEqual(planner.calls, 1)

        self.assertEqual(
            self.store.task(self.task_id)["reason"],
            "waiting_children"
        )

        self.assertEqual(
            len(self.store.read(
                "SELECT * FROM task_graph_nodes"
            )),
            2
        )

    def test_fallback_request_charged_to_parent_task(self):
        controller, planner = self.controller()

        controller.tick()

        requests = self.store.read(
            "SELECT * FROM api_requests"
        )

        self.assertEqual(len(requests), 1)

        self.assertEqual(
            requests[0]["task_id"],
            self.task_id
        )

    def test_invalid_fallback_does_not_repeat(self):
        controller, planner = self.controller(
            valid=False
        )

        controller.tick()

        self.assertEqual(planner.calls, 1)

        self.assertEqual(
            self.store.task(self.task_id)["status"],
            "blocked"
        )

        self.assertEqual(
            self.store.read(
                "SELECT * FROM task_graph_nodes"
            ),
            []
        )

    def test_disabled_feature_retains_old_behavior(self):
        with self.store.tx() as c:
            self.store.put(
                c, "adaptive_decomposition", 0
            )

        controller, planner = self.controller()

        controller.tick()

        self.assertEqual(planner.calls, 0)

        self.assertEqual(
            self.store.task(self.task_id)["reason"],
            "stagnant"
        )


if __name__ == "__main__":
    unittest.main()
