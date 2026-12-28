import tempfile
import unittest

from ai_factory.store import Store


class MultiProjectFairnessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.first = self.store.project("first", "First project")
        self.second = self.store.project("second", "Second project")

    def add_task(self, project, objective):
        return self.store.submit(project, objective, objective, "work", 3)

    def finish(self, task):
        self.store.finish(task["id"], "succeeded", "fixture_verified")

    def test_claims_are_fair_between_projects_and_durable(self):
        self.add_task(self.first, "first one")
        self.add_task(self.first, "first two")
        self.add_task(self.second, "second one")
        self.add_task(self.second, "second two")

        claimed = self.store.claim()
        self.assertEqual(claimed["project_id"], self.first)
        self.finish(claimed)

        claimed = self.store.claim()
        self.assertEqual(claimed["project_id"], self.second)
        self.finish(claimed)

        reopened = Store(self.tmp.name)
        claimed = reopened.claim()
        self.assertEqual(claimed["project_id"], self.first)
        reopened.finish(claimed["id"], "succeeded", "fixture_verified")
        claimed = reopened.claim()
        self.assertEqual(claimed["project_id"], self.second)

    def test_repairs_keep_priority_while_projects_share_repair_turns(self):
        self.add_task(self.first, "first work")
        self.add_task(self.second, "second work")
        first_repair = self.store.submit(
            self.first, "first repair", "first repair", "repair", 3
        )
        second_repair = self.store.submit(
            self.second, "second repair", "second repair", "repair", 3
        )

        claimed = self.store.claim()
        self.assertEqual(claimed["id"], first_repair)
        self.finish(claimed)
        claimed = self.store.claim()
        self.assertEqual(claimed["id"], second_repair)


if __name__ == "__main__":
    unittest.main()
