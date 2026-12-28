"""Offline tests for autonomous planning authority and state changes."""

import tempfile
import unittest

from types import SimpleNamespace

from ai_factory.config import Config
from ai_factory.controller import Controller
from ai_factory.controller import _fit_discovery_prompt
from ai_factory.store import Store


class AutonomousPlannerTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.store = Store(self.tmp.name)
        self.cfg = Config()

        self.project = self.store.project(
            "Planner fixture",
            "Improve the isolated project using measurable tests."
        )

        self.calls = 0
        self.callback = lambda: None

        self.planner = SimpleNamespace(decide=self.decide)

        self.controller = Controller(
            self.cfg,
            self.store,
            self.planner,
            SimpleNamespace()
        )

    def decide(self, prompt):
        self.calls += 1

        self.callback()

        return {
            "action": "task",
            "title": "Testable improvement",
            "objective": "Implement one bounded improvement and pass tests."
        }

    def tasks(self):
        return self.store.read(
            "SELECT id FROM tasks ORDER BY id"
        )

    def test_normal_discovery_creates_task(self):
        self.assertTrue(self.controller.discover())
        self.assertEqual(self.calls, 1)
        self.assertEqual(len(self.tasks()), 1)

    def test_unicode_goal_prompt_obeys_utf8_budget(self):
        goal = "Owner goal with Unicode 🌱" + "界" * 2500
        context = {"name": "fixture", "goal": goal, "memory": ["m" * 4000],
                   "recent_tasks": [], "files": "f" * 4000}
        prompt = _fit_discovery_prompt("planner\n", context, [{"body": "s" * 4000}])
        self.assertLessEqual(len(prompt.encode("utf-8")), 18000)
        self.assertIn(goal, prompt)
        self.assertNotIn("s" * 100, prompt)

    def test_mandatory_unicode_goal_over_budget_fails_closed(self):
        context = {"name": "fixture", "goal": "界" * 7000,
                   "memory": [], "recent_tasks": [], "files": ""}
        with self.assertRaisesRegex(ValueError, "owner_goal_exceeds_prompt_budget"):
            _fit_discovery_prompt("planner\n", context, [])

    def test_stop_before_discovery_prevents_model_call(self):
        self.controller.stopping = True

        self.assertFalse(self.controller.discover())

        self.assertEqual(self.calls, 0)
        self.assertEqual(len(self.tasks()), 0)

    def test_stop_during_discovery_prevents_new_task(self):
        def stop():
            self.controller.stopping = True

        self.callback = stop

        self.assertFalse(self.controller.discover())

        self.assertEqual(self.calls, 1)
        self.assertEqual(len(self.tasks()), 0)

    def test_deactivated_project_rejects_plan(self):
        def deactivate():
            with self.store.tx() as c:
                c.execute(
                    "UPDATE projects SET active=0 WHERE id=?",
                    (self.project,)
                )

        self.callback = deactivate

        self.assertFalse(self.controller.discover())
        self.assertEqual(len(self.tasks()), 0)

    def test_api_gate_during_discovery_rejects_plan(self):
        def gate():
            with self.store.tx() as c:
                self.store.put(
                    c,
                    "api_until",
                    self.store.clock() + 3600
                )

        self.callback = gate

        self.assertFalse(self.controller.discover())
        self.assertEqual(len(self.tasks()), 0)

    def test_blocked_project_rejects_additional_work(self):
        def block():
            task = self.store.submit(
                self.project,
                "Existing task",
                "Existing unresolved work",
                "work",
                1
            )

            with self.store.tx() as c:
                c.execute(
                    "UPDATE tasks SET status='blocked' WHERE id=?",
                    (task,)
                )

        self.callback = block

        self.assertFalse(self.controller.discover())

        self.assertEqual(len(self.tasks()), 1)


if __name__ == "__main__":
    unittest.main()
