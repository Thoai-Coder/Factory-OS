import unittest
from unittest.mock import MagicMock, Mock, patch

from ai_factory.repair_admission import (
    evaluate_route,
    observe_route,
)
from ai_factory.patch_hook import handle_failure


class RepairAdmissionTests(unittest.TestCase):

    def setUp(self):
        self.controller = Mock()
        self.store = self.controller.store
        self.store.tx = MagicMock()

        self.controller.stopping = False
        self.controller.cfg.max_no_progress = 4
        self.controller.cfg.max_sessions = 8

        self.store.setting.return_value = None
        self.store.may_continue.return_value = True
        self.store.read.return_value = []

        self.task = {
            "id": 1,
            "project_id": 1,
            "kind": "work",
            "stale": 0,
            "rotations": 1,
            "last_hash": "a" * 64,
        }

        self.settings = {
            "batch_patch_enabled": "1",
            "batch_patch_export:1": "1",
        }

    def enable(self):
        self.store.setting.side_effect = (
            self.settings.get
        )

    def evaluate(self, policy=None):
        return evaluate_route(
            self.controller,
            self.task,
            policy,
            Mock(),
            {},
        )

    def test_default_disabled(self):
        self.assertEqual(
            self.evaluate()[0], "normal"
        )

    def test_stop(self):
        self.enable()
        self.controller.stopping = True

        self.assertEqual(
            self.evaluate()[1], "operator_stop"
        )

    def test_root_denied(self):
        self.enable()

        with patch(
            "ai_factory.repair_admission.os.geteuid",
            return_value=0,
        ):
            self.assertEqual(
                self.evaluate()[1],
                "root_execution_denied",
            )

    def test_task_permission(self):
        self.enable()
        self.task["id"] = 2

        self.assertEqual(
            self.evaluate()[0], "normal"
        )

    def test_missing_policy(self):
        self.enable()

        self.assertEqual(
            self.evaluate()[1],
            "repair_policy_missing",
        )

    def test_pinned_route(self):
        self.enable()

        self.settings[
            "direct_patch_route:1"
        ] = "batch_patch"

        self.assertEqual(
            self.evaluate()[1],
            "repair_recovery_required",
        )

    def test_stagnant(self):
        self.enable()
        self.task["stale"] = 4

        self.assertEqual(
            self.evaluate()[1], "stagnant"
        )

    def test_session_limit(self):
        self.enable()
        self.task["rotations"] = 8

        self.assertEqual(
            self.evaluate()[1], "session_limit"
        )

    def test_operator_pause(self):
        self.enable()
        self.store.may_continue.return_value = False

        self.assertEqual(
            self.evaluate()[1], "operator_stop"
        )

    def test_checkpoint_mismatch(self):
        self.enable()

        with patch(
            "ai_factory.repair_admission.inventory",
            return_value={},
        ):
            self.assertEqual(
                self.evaluate({})[1],
                "repair_checkpoint_mismatch",
            )

    def test_observation_no_provider(self):
        with patch(
            "ai_factory.repair_admission.evaluate_route",
            return_value=(
                "batch",
                "localized_source_scope",
                {},
            ),
        ):
            self.assertEqual(
                observe_route(
                    self.controller,
                    self.task,
                    {},
                    Mock(),
                    {},
                ),
                "batch",
            )

        self.assertEqual(
            self.store.put.call_count, 2
        )

        self.controller.runner.provider.send\
            .assert_not_called()

    def test_hook_observation(self):
        self.enable()

        self.settings[
            "repair_shadow_enabled"
        ] = "1"

        with patch(
            "ai_factory.repair_admission.observe_route"
        ) as observe:
            with patch(
                "ai_factory.patch_hook.dispatch"
            ) as dispatch:
                handled = handle_failure(
                    self.controller,
                    self.task,
                    {},
                    Mock(),
                    {},
                )

        observe.assert_called_once()
        dispatch.assert_not_called()

        self.assertFalse(handled)

    def test_shadow_disabled(self):
        with patch(
            "ai_factory.repair_admission.observe_route"
        ) as observe:
            self.assertFalse(
                handle_failure(
                    self.controller,
                    self.task,
                    {},
                    Mock(),
                    {},
                )
            )

        observe.assert_not_called()
