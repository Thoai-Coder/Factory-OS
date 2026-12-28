import unittest
from unittest.mock import Mock, patch

from ai_factory.patch_dispatch import admission


class PatchDispatchTests(unittest.TestCase):

    def setUp(self):
        self.controller = Mock()
        self.controller.stopping = False

        self.store = self.controller.store
        self.settings = {
            "direct_patch_enabled": "1",
            "direct_patch_export:1": "1",
        }

        self.store.setting.side_effect = (
            lambda key: self.settings.get(key, "")
        )

        self.store.may_continue.return_value = True
        self.store.read.return_value = []

        self.controller.cfg.max_sessions = 10
        self.controller.cfg.max_no_progress = 4

        self.controller._acceptance_scope_valid.return_value = True

        self.task = {
            "id": 1,
            "project_id": 1,
            "kind": "work",
            "rotations": 1,
            "stale": 0,
            "last_hash": "a" * 64,
        }

        self.policy = {
            "expected_tests": 3,
            "allowed_paths": {"src/value.py"},
        }

        self.feedback = {
            "expected_tests": 3,
        }

        mocks = {
            "os.geteuid": 995,
            "inventory": {"src/value.py": "b" * 64},
            "digest_inventory": "a" * 64,
            "load_feedback": self.feedback,
            "classify_failure": {
                "model_candidate": True
            },
        }

        self.mocks = {}

        for name, value in mocks.items():
            item = patch(
                "ai_factory.patch_dispatch." + name,
                return_value=value,
            )

            self.mocks[name] = item.start()
            self.addCleanup(item.stop)

    def admit(self):
        return admission(
            self.controller,
            self.task,
            self.policy,
            "/unused",
        )

    def test_authorized(self):
        result = self.admit()
        self.assertEqual(result["task_id"], 1)
        self.assertEqual(result["expected_tests"], 3)

    def test_disabled(self):
        self.settings["direct_patch_enabled"] = "0"
        self.assertIsNone(self.admit())

    def test_export_denied(self):
        self.settings.pop("direct_patch_export:1")
        self.assertIsNone(self.admit())

    def test_root_denied(self):
        self.mocks["os.geteuid"].return_value = 0
        self.assertIsNone(self.admit())

    def test_controller_stopping(self):
        self.controller.stopping = True
        self.assertIsNone(self.admit())

    def test_task_paused(self):
        self.store.may_continue.return_value = False
        self.assertIsNone(self.admit())

    def test_session_limit(self):
        self.task["rotations"] = 10
        self.assertIsNone(self.admit())

    def test_stale_limit(self):
        self.task["stale"] = 4
        self.assertIsNone(self.admit())

    def test_missing_policy(self):
        self.policy = None
        self.assertIsNone(self.admit())

    def test_changed_checkpoint(self):
        self.mocks["digest_inventory"].return_value = "c" * 64
        self.assertIsNone(self.admit())

    def test_protected_test_changed(self):
        self.store.read.return_value = [
            {
                "path": "tests/test_value.py",
                "digest": "d" * 64,
            }
        ]
        self.assertIsNone(self.admit())

    def test_scope_denied(self):
        self.controller._acceptance_scope_valid.return_value = False
        self.assertIsNone(self.admit())

    def test_test_count_mismatch(self):
        self.feedback["expected_tests"] = 4
        self.assertIsNone(self.admit())

    def test_non_source_failure(self):
        self.mocks["classify_failure"].return_value = {
            "model_candidate": False
        }
        self.assertIsNone(self.admit())

    def test_test_only_scope(self):
        self.policy["allowed_paths"] = {
            "tests/test_value.py"
        }
        self.assertIsNone(self.admit())

    def test_recovery_policy_not_bypassed(self):
        self.settings["verify_recovery:1"] = "pinned"
        self.assertIsNone(self.admit())
