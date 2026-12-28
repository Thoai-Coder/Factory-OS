import unittest

from unittest.mock import Mock, patch

from ai_factory.repair_router import (
    select_route,
    task_permissions,
)


class RepairRouterTests(unittest.TestCase):

    def setUp(self):
        self.baseline = {
            "src/a.py": "a" * 64,
            "src/b.py": "b" * 64,
            "tests/test_a.py": "c" * 64,
        }

        self.options = {
            "direct_enabled": True,
            "batch_enabled": True,
            "policy": {
                "allowed_paths": {
                    "src/a.py", "src/b.py"
                },
                "baseline_inventory": self.baseline,
                "expected_tests": 1,
            },
            "current": dict(self.baseline),
            "feedback": {"expected_tests": 1},
            "locations": {
                "src/a.py": {"lines": [1]},
                "src/b.py": {"lines": [2]},
            },
        }

    def route(self, **kwargs):
        options = dict(self.options)
        options.update(kwargs)

        with patch(
            "ai_factory.repair_router.classify_failure",
            return_value={"model_candidate": True},
        ):
            return select_route(**options)[0]

    def test_disabled(self):
        self.assertEqual(
            self.route(
                direct_enabled=False,
                batch_enabled=False,
            ),
            "normal",
        )

    def test_batch(self):
        self.assertEqual(self.route(), "batch")

    def test_single_source(self):
        self.options["policy"]["allowed_paths"] = {
            "src/a.py"
        }

        self.assertEqual(self.route(), "direct")

    def test_legacy_direct(self):
        self.assertEqual(
            self.route(batch_enabled=False),
            "direct",
        )

    def test_stop(self):
        self.assertEqual(
            self.route(stopping=True),
            "blocked",
        )

    def test_budget(self):
        self.assertEqual(
            self.route(budget_available=False),
            "blocked",
        )

    def test_pinned(self):
        self.assertEqual(
            self.route(pinned=True),
            "blocked",
        )

    def test_missing_policy(self):
        self.assertEqual(
            self.route(policy=None),
            "blocked",
        )

    def test_missing_locations(self):
        self.assertEqual(
            self.route(locations={}),
            "blocked",
        )

    def test_unknown_location(self):
        self.assertEqual(
            self.route(locations={
                "src/unknown.py": {"lines": [1]}
            }),
            "blocked",
        )

    def test_invalid_line(self):
        self.assertEqual(
            self.route(locations={
                "src/a.py": {"lines": [0]}
            }),
            "blocked",
        )

    def test_empty_location(self):
        self.assertEqual(
            self.route(locations={
                "src/a.py": {}
            }),
            "blocked",
        )

    def test_invalid_symbol(self):
        self.assertEqual(
            self.route(locations={
                "src/a.py": {"symbols": ["../x"]}
            }),
            "blocked",
        )

    def test_test_count_mismatch(self):
        self.assertEqual(
            self.route(
                feedback={"expected_tests": 2}
            ),
            "blocked",
        )

    def test_protected_test_changed(self):
        current = dict(self.baseline)
        current["tests/test_a.py"] = "f" * 64

        self.assertEqual(
            self.route(current=current),
            "blocked",
        )

    def test_removed_file(self):
        current = dict(self.baseline)
        del current["src/a.py"]

        self.assertEqual(
            self.route(current=current),
            "blocked",
        )

    def test_unknown_added_file(self):
        current = dict(self.baseline)
        current["src/unknown.py"] = "f" * 64

        self.assertEqual(
            self.route(current=current),
            "blocked",
        )

    def test_permissions_default_denied(self):
        store = Mock()
        store.setting.return_value = None

        self.assertEqual(
            task_permissions(store, 1),
            {
                "direct_enabled": False,
                "batch_enabled": False,
            },
        )

    def test_batch_permission_task_specific(self):
        store = Mock()

        settings = {
            "batch_patch_enabled": "1",
            "batch_patch_export:1": "1",
        }

        store.setting.side_effect = settings.get

        self.assertTrue(
            task_permissions(store, 1)["batch_enabled"]
        )

        self.assertFalse(
            task_permissions(store, 2)["batch_enabled"]
        )

    def test_global_permission_insufficient(self):
        store = Mock()

        store.setting.side_effect = {
            "batch_patch_enabled": "1"
        }.get

        self.assertFalse(
            task_permissions(store, 1)["batch_enabled"]
        )
