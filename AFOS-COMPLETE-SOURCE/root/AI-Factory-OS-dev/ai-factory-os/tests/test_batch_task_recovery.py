import unittest
from unittest.mock import Mock, patch

from ai_factory.batch_task_recovery import (
    recover_committed_batch_tasks,
)


class BatchTaskRecoveryTests(unittest.TestCase):

    def setUp(self):
        self.controller = Mock()
        self.controller.stopping = False
        self.store = self.controller.store

        self.task = {
            "id": 1,
            "project_id": 1,
            "last_hash": "a" * 64,
            "recovery_session": "session-1",
        }

        self.current = {"src/a.py": "b" * 64}
        self.policy = {"expected_tests": 1}

        self.store.may_continue.return_value = True
        self.store.setting.return_value = "batch_patch"
        self.store.task.return_value = self.task
        self.store.finish.return_value = "succeeded"

        self.controller._test_acceptance_policy.return_value = (
            self.policy
        )
        self.controller._acceptance_scope_valid.return_value = True

        self.store.read.side_effect = self.read

        self.mock("os.geteuid", return_value=995)
        self.mock("BatchBridge")
        self.catalog = self.mock("BatchCatalog").return_value

        self.catalog.load.return_value = (
            {
                "task_id": 1,
                "project_id": 1,
                "after": "a" * 64,
                "expected_tests": 1,
            },
            {},
            "resolved",
        )

        self.catalog.bridge.commits.validate_scope.return_value = (
            {}, self.current
        )

        self.mock("inventory", return_value=self.current)
        self.mock("digest_inventory", return_value="a" * 64)

        self.verifier = self.mock(
            "IndependentPatchVerifier"
        ).return_value

        self.verifier.return_value = (
            True, "unittest_passed=1"
        )

    def mock(self, name, **kwargs):
        p = patch(
            "ai_factory.batch_task_recovery." + name,
            **kwargs
        )
        self.addCleanup(p.stop)
        return p.start()

    def read(self, sql, *args):
        if "sqlite_master" in sql:
            return [
                {"name": "batch_catalog"},
                {"name": "batch_commits"},
            ]
        if "SELECT t.*" in sql:
            return [self.task]
        if "JOIN checkpoints" in sql:
            return [{"verified": 1}]
        return []

    def recover(self):
        return recover_committed_batch_tasks(
            self.controller
        )

    def test_verified_commit_completed(self):
        self.assertEqual(self.recover(), 1)
        self.verifier.assert_called_once()
        self.store.finish.assert_called_once()

    def test_failed_verification_not_completed(self):
        self.verifier.return_value = (
            False, "verification_failed"
        )
        self.assertEqual(self.recover(), 0)
        self.store.finish.assert_not_called()

    def test_wrong_test_count_not_completed(self):
        self.verifier.return_value = (
            True, "unittest_passed=2"
        )
        self.assertEqual(self.recover(), 0)
        self.store.finish.assert_not_called()

    def test_operator_stop(self):
        self.controller.stopping = True
        self.assertEqual(self.recover(), 0)
        self.verifier.assert_not_called()
        self.store.finish.assert_not_called()

    def test_wrong_route_not_completed(self):
        self.store.setting.return_value = "direct_patch"
        self.assertEqual(self.recover(), 0)
        self.verifier.assert_not_called()
        self.store.finish.assert_not_called()

    def test_invalid_catalog_not_completed(self):
        self.catalog.load.side_effect = ValueError(
            "catalog_binding_invalid"
        )
        self.assertEqual(self.recover(), 0)
        self.store.finish.assert_not_called()

    def test_missing_commit_evidence(self):
        original = self.read

        def read(sql, *args):
            if "JOIN checkpoints" in sql:
                return []
            return original(sql, *args)

        self.store.read.side_effect = read
        self.assertEqual(self.recover(), 0)
        self.verifier.assert_not_called()
        self.store.finish.assert_not_called()

    def test_unresolved_session_not_completed(self):
        original = self.read

        def read(sql, *args):
            if "SELECT id FROM sessions" in sql:
                return [{"id": "open-session"}]
            return original(sql, *args)

        self.store.read.side_effect = read
        self.assertEqual(self.recover(), 0)
        self.store.finish.assert_not_called()
