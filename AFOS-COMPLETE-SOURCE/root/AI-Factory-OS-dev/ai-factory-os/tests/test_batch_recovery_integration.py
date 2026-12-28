import unittest

from types import SimpleNamespace

import test_batch_end_to_end as fixtures

from ai_factory.batch_task_recovery import (
    recover_committed_batch_tasks,
)
from ai_factory.batch_startup import recover_batch_startup
from ai_factory.controller import Controller, worker_lock
from ai_factory.patch_route import route_key
from ai_factory.workspace import inventory


class BatchRecoveryIntegrationTests(unittest.TestCase):

    def setUp(self):
        self.fixture = fixtures.BatchEndToEndTests(
            methodName="test_complete_two_file_repair"
        )

        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()

        self.f = self.fixture.f

        result = self.fixture.run_repair()

        self.assertEqual(result["status"], "committed")
        self.assertEqual(
            inventory(self.f.work), self.f.after
        )

        with self.f.store.tx() as conn:
            self.f.store.put(
                conn,
                route_key(self.f.task),
                "batch_patch",
            )

        policy = {
            "baseline_inventory": self.f.before,
            "allowed_paths": set(self.fixture.changed),
            "expected_tests": self.f.record["expected_tests"],
        }

        self.controller = SimpleNamespace(
            store=self.f.store,
            workspace=self.f.manager,
            stopping=False,
            _test_acceptance_policy=lambda task: policy,
            _acceptance_scope_valid=(
                Controller._acceptance_scope_valid
            ),
        )

        self.requests_before = self.f.store.read(
            "SELECT * FROM api_requests ORDER BY id"
        )

    def recover(self):
        with worker_lock(self.f.store.root):
            recover_batch_startup(
                self.f.store,
                self.f.manager,
            )

            return recover_committed_batch_tasks(
                self.controller
            )

    def assert_no_new_api(self):
        self.assertEqual(
            self.f.store.read(
                "SELECT * FROM api_requests ORDER BY id"
            ),
            self.requests_before,
        )

        self.fixture.provider.send.assert_called_once()

    def test_recover_real_committed_task(self):
        self.assertEqual(
            self.f.store.task(self.f.task)["status"],
            "running",
        )

        self.assertEqual(self.recover(), 1)

        self.assertEqual(
            self.f.store.task(self.f.task)["status"],
            "succeeded",
        )

        self.assertEqual(
            inventory(self.f.work), self.f.after
        )

        self.assertEqual(self.recover(), 0)
        self.assert_no_new_api()

    def test_changed_workspace_not_accepted(self):
        path = self.f.work / self.fixture.changed[0]

        path.write_text(
            path.read_text() + "\n# changed after commit\n"
        )

        self.assertEqual(self.recover(), 0)

        self.assertNotEqual(
            self.f.store.task(self.f.task)["status"],
            "succeeded",
        )

        self.assert_no_new_api()

    def test_operator_stop_preserves_commit(self):
        self.controller.stopping = True

        self.assertEqual(self.recover(), 0)

        self.assertEqual(
            self.f.store.task(self.f.task)["status"],
            "running",
        )

        self.assertEqual(
            inventory(self.f.work), self.f.after
        )

        self.assert_no_new_api()

        self.controller.stopping = False
        self.assertEqual(self.recover(), 1)
        self.assert_no_new_api()
