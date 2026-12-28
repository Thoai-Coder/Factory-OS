import unittest

from ai_factory.batch_recovery import recovery_plan
from ai_factory.patch_scope import build_repair_scope


class BatchRecoveryTests(unittest.TestCase):

    def setUp(self):
        self.a = "src/a.py"
        self.b = "src/b.py"
        self.c = "src/c.py"
        self.test = "tests/test_original.py"

        self.before = {
            self.a: "1" * 64,
            self.b: "2" * 64,
            self.c: "3" * 64,
            self.test: "4" * 64,
        }

        self.after = {
            **self.before,
            self.a: "5" * 64,
            self.b: "6" * 64,
        }

        self.scope = build_repair_scope(
            trusted_baseline=self.before,
            current_inventory=self.before,
            protected_tests={
                self.test: self.before[self.test]
            },
            allowed_paths={self.a, self.b},
        )

        self.partial = {
            **self.before,
            self.a: self.after[self.a],
        }

    def plan(self, current, state="prepared"):
        return recovery_plan(
            self.before,
            self.after,
            current,
            scope=self.scope,
            sqlite_state=state,
        )

    def test_original(self):
        result = self.plan(self.before)
        self.assertEqual(
            result["action"], "preserve_original"
        )

    def test_partial(self):
        result = self.plan(self.partial)
        self.assertEqual(result["state"], "partial")
        self.assertEqual(
            result["restore_paths"], [self.a]
        )

    def test_all_applied_uncommitted(self):
        result = self.plan(self.after)
        self.assertEqual(
            result["action"], "rollback_required"
        )
        self.assertEqual(
            result["restore_paths"], [self.a, self.b]
        )

    def test_committed(self):
        result = self.plan(self.after, "committed")
        self.assertEqual(
            result["action"], "preserve_committed"
        )

    def test_committed_partial_denied(self):
        with self.assertRaises(ValueError):
            self.plan(self.partial, "committed")

    def test_committed_original_denied(self):
        with self.assertRaises(ValueError):
            self.plan(self.before, "committed")

    def test_rolled_back(self):
        result = self.plan(
            self.before, "rolled_back"
        )
        self.assertEqual(
            result["action"], "preserve_original"
        )

    def test_rolled_back_partial_denied(self):
        with self.assertRaises(ValueError):
            self.plan(self.partial, "rolled_back")

    def test_unknown_version_denied(self):
        current = {
            **self.partial,
            self.b: "9" * 64,
        }
        with self.assertRaises(ValueError):
            self.plan(current)

    def test_external_mutation_denied(self):
        current = {
            **self.partial,
            self.c: "9" * 64,
        }
        with self.assertRaises(ValueError):
            self.plan(current)

    def test_protected_test_mutation_denied(self):
        current = {
            **self.partial,
            self.test: "9" * 64,
        }
        with self.assertRaises(ValueError):
            self.plan(current)

    def test_missing_file_denied(self):
        current = dict(self.partial)
        del current[self.b]

        with self.assertRaises(ValueError):
            self.plan(current)

    def test_added_file_denied(self):
        current = {
            **self.partial,
            "src/extra.py": "9" * 64,
        }
        with self.assertRaises(ValueError):
            self.plan(current)

    def test_unauthorized_after_denied(self):
        self.after[self.c] = "9" * 64

        with self.assertRaises(ValueError):
            self.plan(self.before)

    def test_invalid_sqlite_state_denied(self):
        with self.assertRaises(ValueError):
            self.plan(self.before, "unknown")

    def test_plan_does_not_authorize_execution(self):
        result = self.plan(self.partial)
        self.assertIs(
            result["execution_authorized"], False
        )
