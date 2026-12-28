import copy
import unittest

from ai_factory.localized_patch import sha256
from ai_factory.patch_scope import (
    build_repair_scope,
    validate_repair_inventory,
    validate_context_binding,
)


class PatchScopeTests(unittest.TestCase):

    def setUp(self):
        self.source = "src/controller.py"
        self.original_test = "tests/test_original.py"
        self.new_test = "tests/test_new.py"

        self.baseline = {
            self.source: "a" * 64,
            self.original_test: "b" * 64,
        }

        self.current = {
            **self.baseline,
            self.new_test: "c" * 64,
        }

        self.protected = {
            self.original_test: "b" * 64,
        }

    def scope(self, **options):
        defaults = {
            "trusted_baseline": self.baseline,
            "current_inventory": self.current,
            "protected_tests": self.protected,
            "allowed_paths": {
                self.source,
                self.new_test,
            },
            "authorized_new_tests": {self.new_test},
        }

        defaults.update(options)

        return build_repair_scope(**defaults)

    def test_valid_scope(self):
        scope = self.scope()

        self.assertEqual(
            scope["editable_paths"],
            {self.source, self.new_test},
        )

    def test_no_execution_authority(self):
        self.assertIs(
            self.scope()["execution_authorized"],
            False,
        )

    def test_original_test_denied(self):
        with self.assertRaises(ValueError):
            self.scope(
                allowed_paths={
                    self.source,
                    self.new_test,
                    self.original_test,
                }
            )

    def test_new_test_requires_authorization(self):
        with self.assertRaises(ValueError):
            self.scope(authorized_new_tests=set())

    def test_accepted_test_denied(self):
        self.protected[self.new_test] = "c" * 64

        with self.assertRaises(ValueError):
            self.scope()

    def test_changed_original_test_denied(self):
        self.current[self.original_test] = "d" * 64

        with self.assertRaises(ValueError):
            self.scope()

    def test_missing_original_file_denied(self):
        del self.current[self.source]

        with self.assertRaises(ValueError):
            self.scope()

    def test_unknown_added_file_denied(self):
        self.current["src/unknown.py"] = "d" * 64

        with self.assertRaises(ValueError):
            self.scope()

    def test_config_edit_denied(self):
        with self.assertRaises(ValueError):
            self.scope(
                allowed_paths={
                    self.source,
                    self.new_test,
                    "config.json",
                }
            )

    def test_traversal_denied(self):
        with self.assertRaises(ValueError):
            self.scope(
                allowed_paths={
                    self.source,
                    self.new_test,
                    "src/../outside.py",
                }
            )

    def test_source_repair_allowed(self):
        candidate = dict(self.current)
        candidate[self.source] = "d" * 64

        self.assertEqual(
            validate_repair_inventory(
                self.scope(), candidate
            ),
            {self.source},
        )

    def test_new_test_repair_allowed(self):
        candidate = dict(self.current)
        candidate[self.new_test] = "d" * 64

        self.assertEqual(
            validate_repair_inventory(
                self.scope(), candidate
            ),
            {self.new_test},
        )

    def test_multiple_authorized_repairs(self):
        candidate = dict(self.current)
        candidate[self.source] = "d" * 64
        candidate[self.new_test] = "e" * 64

        self.assertEqual(
            validate_repair_inventory(
                self.scope(), candidate
            ),
            {self.source, self.new_test},
        )

    def test_candidate_deletion_denied(self):
        candidate = dict(self.current)
        del candidate[self.new_test]

        with self.assertRaises(ValueError):
            validate_repair_inventory(
                self.scope(), candidate
            )

    def test_candidate_original_test_denied(self):
        candidate = dict(self.current)
        candidate[self.original_test] = "d" * 64

        with self.assertRaises(ValueError):
            validate_repair_inventory(
                self.scope(), candidate
            )


class ContextBindingTests(unittest.TestCase):

    def setUp(self):
        self.original = (
            b"def first():\n"
            b"    return 1\n"
            b"\n"
            b"def second():\n"
            b"    return 2\n"
        )

        fragment = (
            "def first():\n"
            "    return 1\n"
        )

        self.context = {
            "path": "src/example.py",
            "before_sha256": sha256(self.original),
            "fragments": [{
                "start": 1,
                "end": 2,
                "source": fragment,
                "fragment_sha256": sha256(
                    fragment.encode()
                ),
            }],
        }

        self.proposal = {
            "path": "src/example.py",
            "before_sha256": sha256(self.original),
            "edits": [{
                "old": "return 1",
                "new": "return 3",
            }],
        }

    def validate(self):
        return validate_context_binding(
            self.proposal,
            self.context,
            original=self.original,
        )

    def test_inside_context_allowed(self):
        self.assertTrue(self.validate())

    def test_outside_context_denied(self):
        self.proposal["edits"][0]["old"] = "return 2"

        with self.assertRaises(ValueError):
            self.validate()

    def test_context_hash_mismatch(self):
        self.context["before_sha256"] = "0" * 64

        with self.assertRaises(ValueError):
            self.validate()

    def test_tampered_fragment_denied(self):
        self.context["fragments"][0]["source"] = (
            "def forged():\n"
        )

        with self.assertRaises(ValueError):
            self.validate()

    def test_cross_region_edit_denied(self):
        self.proposal["edits"][0]["old"] = (
            "return 1\n\n"
            "def second():"
        )

        with self.assertRaises(ValueError):
            self.validate()
