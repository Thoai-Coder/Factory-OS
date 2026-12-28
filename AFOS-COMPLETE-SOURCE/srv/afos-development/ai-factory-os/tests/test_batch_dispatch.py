import unittest
from unittest.mock import Mock, patch

from ai_factory.batch_dispatch import dispatch_batch


class BatchDispatchTests(unittest.TestCase):

    def setUp(self):
        self.controller = Mock()
        self.controller.stopping = False

        self.store = self.controller.store
        self.store.read.return_value = []

        self.task = {
            "id": 1,
            "project_id": 1,
            "last_hash": "a" * 64,
            "objective": "Repair authorized source",
        }

        self.store.task.return_value = self.task
        self.store.new_session.return_value = "session-1"

        self.settings = {
            "batch_execution_enabled": "1",
            "batch_patch_enabled": "1",
            "batch_patch_export:1": "1",
        }

        self.store.setting.side_effect = self.settings.get

        self.policy = {
            "baseline_inventory": {},
            "allowed_paths": {"src/a.py"},
            "expected_tests": 1,
        }

        self.workspace = Mock()

        self.before = {
            "src/a.py": "b" * 64,
        }

        self.locations = {
            "src/a.py": {"lines": [1]},
        }

        self.route = self.mock(
            "evaluate_route",
            return_value=(
                "batch", "localized", self.locations
            ),
        )

        self.mock(
            "inventory",
            return_value=self.before,
        )

        self.mock(
            "build_repair_scope",
            return_value={},
        )

        self.pin = self.mock(
            "pin_batch_route",
            return_value=True,
        )

        self.coordinator = self.mock(
            "BatchCoordinator"
        )

        self.worker = self.coordinator.return_value

        self.worker.run.return_value = {
            "status": "rejected",
            "fallback_allowed": False,
        }

    def mock(self, name, **options):
        context = patch(
            "ai_factory.batch_dispatch." + name,
            **options,
        )

        result = context.start()
        self.addCleanup(context.stop)
        return result

    def dispatch(self):
        return dispatch_batch(
            self.controller,
            self.task,
            self.policy,
            self.workspace,
            {},
        )

    def test_disabled_by_default(self):
        self.settings.clear()

        self.assertFalse(self.dispatch())
        self.route.assert_not_called()
        self.worker.run.assert_not_called()

    def test_global_permission_denied(self):
        self.settings["batch_patch_enabled"] = "0"

        self.assertFalse(self.dispatch())
        self.worker.run.assert_not_called()

    def test_export_permission_denied(self):
        self.settings["batch_patch_export:1"] = "0"

        self.assertFalse(self.dispatch())
        self.worker.run.assert_not_called()

    def test_direct_route_preserved(self):
        self.route.return_value = (
            "direct", "single_source", {}
        )

        self.assertFalse(self.dispatch())
        self.pin.assert_not_called()

    def test_blocked_route_no_fallback(self):
        self.route.return_value = (
            "blocked", "repair_scope_invalid", {}
        )

        self.assertTrue(self.dispatch())

        self.store.finish.assert_called_once_with(
            1, "blocked", "repair_scope_invalid"
        )

        self.worker.run.assert_not_called()

    def test_operator_stop(self):
        self.controller.stopping = True

        self.assertTrue(self.dispatch())
        self.pin.assert_not_called()
        self.worker.run.assert_not_called()

    def test_pin_denied(self):
        self.pin.return_value = False

        self.assertTrue(self.dispatch())
        self.store.new_session.assert_not_called()
        self.worker.run.assert_not_called()

    def test_session_denied(self):
        self.store.new_session.return_value = None

        self.assertTrue(self.dispatch())
        self.worker.run.assert_not_called()

    def test_rejected_no_fallback(self):
        self.assertTrue(self.dispatch())

        self.worker.run.assert_called_once()

        self.store.finish.assert_called_once_with(
            1, "blocked", "batch_verification_failed"
        )

        self.store.session_end.assert_called_once()

    def test_unexpected_fallback_denied(self):
        self.worker.run.return_value = {
            "status": "rejected",
            "fallback_allowed": True,
        }

        with self.assertRaises(RuntimeError):
            self.dispatch()

        self.store.finish.assert_not_called()

    def test_exception_preserves_recovery(self):
        self.worker.run.side_effect = RuntimeError(
            "simulated_failure"
        )

        with self.assertRaises(RuntimeError):
            self.dispatch()

        self.pin.assert_called_once()
        self.worker.run.assert_called_once()
        self.store.finish.assert_not_called()

    def test_missing_commit_evidence(self):
        self.worker.run.return_value = {
            "status": "committed",
            "checkpoint": "a" * 64,
            "fallback_allowed": False,
        }

        self.mock(
            "digest_inventory",
            return_value="a" * 64,
        )

        self.controller._acceptance_scope_valid\
            .return_value = True

        with self.assertRaisesRegex(
            RuntimeError,
            "batch_commit_evidence_missing",
        ):
            self.dispatch()

        self.store.finish.assert_not_called()

    def test_success_requires_commit_evidence(self):
        self.worker.run.return_value = {
            "status": "committed",
            "checkpoint": "a" * 64,
            "fallback_allowed": False,
        }

        self.mock(
            "digest_inventory",
            return_value="a" * 64,
        )

        self.controller._acceptance_scope_valid\
            .return_value = True

        self.store.read.side_effect = [
            [],
            [{"verified": 1}],
        ]

        self.assertTrue(self.dispatch())

        self.store.finish.assert_called_once_with(
            1,
            "succeeded",
            "unittest_passed=1",
            "verified batch patch; unittest_passed=1",
            tests={},
        )

        self.store.session_end.assert_not_called()
