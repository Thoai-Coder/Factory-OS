import unittest

from unittest.mock import Mock, MagicMock, patch

from ai_factory.patch_hook import handle_failure


class PatchHookTests(unittest.TestCase):

    def setUp(self):
        self.controller = Mock()
        self.controller.stopping = False
        self.controller.cfg.max_no_progress = 4
        self.controller.cfg.max_sessions = 10

        self.store = self.controller.store

        self.store.tx = MagicMock()
        self.connection = Mock()

        self.store.tx.return_value.__enter__.return_value = (
            self.connection
        )

        self.store.tx.return_value.__exit__.return_value = False

        self.settings = {
            "direct_patch_enabled": "1",
            "direct_patch_export:1": "1",
        }

        self.store.setting.side_effect = (
            lambda key: self.settings.get(key, "")
        )

        self.store.may_continue.return_value = True

        self.task = {
            "id": 1,
            "project_id": 1,
            "stale": 0,
            "rotations": 1,
        }

        self.policy = {
            "expected_tests": 3,
        }

        self.original_tests = {
            "tests/test_value.py": "b" * 64,
        }

        self.content = {
            **self.original_tests,
            "src/value.py": "c" * 64,
        }

        self.digest = "d" * 64

        self.store.task.return_value = {
            **self.task,
            "last_hash": self.digest,
        }

        self.store.read.return_value = [
            {"verified": 1}
        ]

        self.controller._acceptance_scope_valid.return_value = True

        self.result = {
            "status": "verified",
            "fallback_allowed": False,
            "checkpoint": self.digest,
            "session_id": "repair-session",
            "evidence": "unittest_passed=3",
        }

        self.dispatch = self.start_patch(
            "dispatch", self.result
        )

        self.inventory = self.start_patch(
            "inventory", self.content
        )

        self.start_patch(
            "digest_inventory", self.digest
        )

    def start_patch(self, name, value):
        item = patch(
            "ai_factory.patch_hook." + name,
            return_value=value,
        )

        result = item.start()
        self.addCleanup(item.stop)

        return result

    def handle(self):
        return handle_failure(
            self.controller,
            self.task,
            self.policy,
            "/unused",
            self.original_tests,
        )

    def test_disabled_preserves_old_route(self):
        self.settings["direct_patch_enabled"] = "0"

        self.assertFalse(self.handle())
        self.dispatch.assert_not_called()

    def test_export_denied_preserves_old_route(self):
        self.settings.pop("direct_patch_export:1")

        self.assertFalse(self.handle())
        self.dispatch.assert_not_called()

    def test_verified_finishes_task(self):
        self.assertTrue(self.handle())

        self.store.finish.assert_called_once_with(
            1,
            "succeeded",
            "unittest_passed=3",
            "verified direct patch; unittest_passed=3",
            tests=self.original_tests,
        )

        self.store.tx.assert_called_once_with()

        self.store.put.assert_called_once_with(
            self.connection,
            "api_failures",
            0,
        )

    def test_session_not_closed_twice(self):
        self.handle()

        self.store.session_end.assert_not_called()

    def test_ineligible_no_fallback(self):
        self.dispatch.return_value = None

        self.assertTrue(self.handle())

        self.store.finish.assert_called_once_with(
            1,
            "blocked",
            "direct_patch_not_eligible",
        )

    def test_deferred_no_fallback(self):
        self.dispatch.return_value = {
            "status": "deferred",
            "fallback_allowed": False,
        }

        self.assertTrue(self.handle())

        self.store.finish.assert_called_once_with(
            1,
            "blocked",
            "direct_patch_deferred",
        )

    def test_invalid_fallback_denied(self):
        self.result["fallback_allowed"] = True

        with self.assertRaisesRegex(
            RuntimeError,
            "patch_fallback_policy_invalid",
        ):
            self.handle()

        self.store.finish.assert_not_called()

    def test_operator_stop(self):
        self.controller.stopping = True

        self.assertTrue(self.handle())

        self.dispatch.assert_not_called()

        self.store.finish.assert_called_once_with(
            1, "paused", "operator_stop"
        )

    def test_stale_limit(self):
        self.task["stale"] = 4

        self.assertTrue(self.handle())
        self.dispatch.assert_not_called()

        self.store.finish.assert_called_once_with(
            1, "blocked", "stagnant"
        )

    def test_session_limit(self):
        self.task["rotations"] = 10

        self.assertTrue(self.handle())
        self.dispatch.assert_not_called()

        self.store.finish.assert_called_once_with(
            1, "blocked", "session_limit"
        )

    def test_wrong_evidence_denied(self):
        self.result["evidence"] = "unittest_passed=2"

        with self.assertRaisesRegex(
            RuntimeError,
            "patch_final_evidence_invalid",
        ):
            self.handle()

        self.store.finish.assert_not_called()

    def test_missing_schema_denied(self):
        self.store.read.return_value = []

        with self.assertRaisesRegex(
            RuntimeError,
            "patch_commit_missing",
        ):
            self.handle()

        self.store.finish.assert_not_called()
        self.store.session_end.assert_not_called()

    def test_missing_commit_denied(self):
        self.store.read.side_effect = [
            [{"schema": 1}],
            [],
        ]

        with self.assertRaisesRegex(
            RuntimeError,
            "patch_commit_missing",
        ):
            self.handle()

        self.store.finish.assert_not_called()

    def test_missing_checkpoint_evidence_denied(self):
        self.store.read.side_effect = [
            [{"schema": 1}],
            [{"verified": 1}],
            [],
        ]

        with self.assertRaisesRegex(
            RuntimeError,
            "patch_checkpoint_evidence_missing",
        ):
            self.handle()

        self.store.finish.assert_not_called()

    def test_protected_test_changed(self):
        self.inventory.return_value = {
            "src/value.py": "c" * 64,
            "tests/test_value.py": "x" * 64,
        }

        self.assertTrue(self.handle())

        self.dispatch.assert_not_called()

        self.store.finish.assert_called_once_with(
            1,
            "blocked",
            "existing_tests_changed",
        )
