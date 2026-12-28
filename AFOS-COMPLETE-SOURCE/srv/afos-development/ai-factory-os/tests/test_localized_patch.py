import tempfile
import unittest

from pathlib import Path

from ai_factory.localized_patch import (
    prepare_localized_patch,
    MAX_FILE_BYTES,
)
from ai_factory.workspace import inventory


class LocalizedPatchTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)

        (self.root / "src").mkdir()
        (self.root / "tests").mkdir()

        self.path = "src/value.py"
        self.source = self.root / self.path

        self.source.write_text(
            "value = 1\nother = 3\n"
        )

        (self.root / "tests/test_value.py").write_text(
            "# protected test\n"
        )

        self.baseline = inventory(self.root)

    def proposal(self, old="value = 1", new="value = 2"):
        return {
            "path": self.path,
            "before_sha256": self.baseline[self.path],
            "edits": [{"old": old, "new": new}],
        }

    def prepare(self, proposal=None, allowed=None):
        return prepare_localized_patch(
            self.root,
            self.proposal() if proposal is None else proposal,
            allowed_paths=(
                {self.path} if allowed is None else allowed
            ),
            expected_inventory=self.baseline,
        )

    def test_valid_patch(self):
        result = self.prepare()
        self.assertEqual(
            result["replacement"],
            "value = 2\nother = 3\n",
        )

    def test_large_source(self):
        self.source.write_text(
            "# padding\n" * 6000
            + "value = 1\n"
        )
        self.baseline = inventory(self.root)

        result = self.prepare()

        self.assertGreater(
            len(result["replacement"]), 16384
        )
        self.assertTrue(
            result["replacement"].endswith("value = 2\n")
        )

    def test_no_workspace_write(self):
        self.prepare()
        self.assertEqual(
            inventory(self.root), self.baseline
        )

    def test_execution_not_authorized(self):
        self.assertIs(
            self.prepare()["execution_authorized"], False
        )

    def test_wrong_hash(self):
        proposal = self.proposal()
        proposal["before_sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            self.prepare(proposal)

    def test_unauthorized_path(self):
        with self.assertRaises(ValueError):
            self.prepare(allowed=set())

    def test_protected_test_path(self):
        proposal = self.proposal()
        proposal["path"] = "tests/test_value.py"
        with self.assertRaises(ValueError):
            self.prepare(
                proposal,
                allowed={"tests/test_value.py"},
            )

    def test_traversal(self):
        proposal = self.proposal()
        proposal["path"] = "src/../outside.py"
        with self.assertRaises(ValueError):
            self.prepare(proposal)

    def test_missing_fragment(self):
        with self.assertRaises(ValueError):
            self.prepare(
                self.proposal("missing = 1", "missing = 2")
            )

    def test_ambiguous_fragment(self):
        self.source.write_text(
            "value = 1\nvalue = 1\n"
        )
        self.baseline = inventory(self.root)

        with self.assertRaises(ValueError):
            self.prepare()

    def test_overlapping_occurrences(self):
        self.source.write_text("value = 111\n")
        self.baseline = inventory(self.root)

        with self.assertRaises(ValueError):
            self.prepare(self.proposal("11", "22"))

    def test_invalid_python(self):
        with self.assertRaises(ValueError):
            self.prepare(
                self.proposal("value = 1", "value = (")
            )

    def test_empty_old(self):
        with self.assertRaises(ValueError):
            self.prepare(self.proposal("", "value = 2"))

    def test_unchanged_fragment(self):
        with self.assertRaises(ValueError):
            self.prepare(
                self.proposal("value = 1", "value = 1")
            )

    def test_multiple_edits(self):
        proposal = self.proposal()

        proposal["edits"].append({
            "old": "other = 3",
            "new": "other = 4",
        })

        result = self.prepare(proposal)

        self.assertEqual(result["edit_count"], 2)
        self.assertEqual(
            result["replacement"],
            "value = 2\nother = 4\n",
        )

    def test_overlapping_edits(self):
        proposal = self.proposal()

        proposal["edits"].append({
            "old": "value = 1\nother",
            "new": "value = 2\nother",
        })

        with self.assertRaises(ValueError):
            self.prepare(proposal)

    def test_edit_limit(self):
        proposal = self.proposal()
        proposal["edits"] *= 5

        with self.assertRaises(ValueError):
            self.prepare(proposal)

    def test_fragment_limit(self):
        with self.assertRaises(ValueError):
            self.prepare(
                self.proposal("value = 1", "#" * 8193)
            )

    def test_file_size_limit(self):
        self.source.write_text(
            "#" * (MAX_FILE_BYTES + 1)
        )
        self.baseline = inventory(self.root)

        with self.assertRaises(ValueError):
            self.prepare()

    def test_workspace_changed(self):
        self.source.write_text("value = 99\n")

        with self.assertRaises(ValueError):
            self.prepare()
