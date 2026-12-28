import tempfile
import unittest
from pathlib import Path

from ai_factory.direct_patch import (
    prepare_patch,
    validate_source_path,
)
from ai_factory.workspace import inventory


class DirectPatchTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.root = Path(self.tmp.name)

        (self.root / "src").mkdir()
        (self.root / "tests").mkdir()

        self.source = self.root / "src/value.py"
        self.source.write_text("value = 1\n")

        self.test = self.root / "tests/test_value.py"
        self.test.write_text("# protected\n")

        self.baseline = inventory(self.root)

        self.proposal = {
            "path": "src/value.py",
            "before_sha256": self.baseline[
                "src/value.py"
            ],
            "replacement": "value = 2\n",
        }

    def prepare(self, proposal=None, scope=None):
        return prepare_patch(
            self.root,
            self.proposal if proposal is None else proposal,
            allowed_paths=(
                {"src/value.py"} if scope is None else scope
            ),
            expected_inventory=self.baseline,
        )

    def test_valid_patch(self):
        result = self.prepare()

        self.assertEqual(result["path"], "src/value.py")
        self.assertFalse(result["execution_authorized"])

        self.assertNotEqual(
            result["before_sha256"],
            result["after_sha256"],
        )

    def test_preparation_never_writes(self):
        self.prepare()
        self.assertEqual(
            inventory(self.root), self.baseline
        )

    def test_path_traversal(self):
        with self.assertRaises(ValueError):
            validate_source_path("src/../outside.py")

    def test_absolute_path(self):
        with self.assertRaises(ValueError):
            validate_source_path("/etc/example.py")

    def test_protected_tests(self):
        with self.assertRaises(ValueError):
            validate_source_path("tests/test_value.py")

    def test_secret_path(self):
        with self.assertRaises(ValueError):
            validate_source_path("src/secret.py")

    def test_unauthorized_scope(self):
        with self.assertRaises(ValueError):
            self.prepare(scope=set())

    def test_wrong_hash(self):
        self.proposal["before_sha256"] = "0" * 64

        with self.assertRaises(ValueError):
            self.prepare()

    def test_changed_workspace(self):
        self.test.write_text("# changed\n")

        with self.assertRaises(ValueError):
            self.prepare()

    def test_invalid_python(self):
        self.proposal["replacement"] = "def broken("

        with self.assertRaises(ValueError):
            self.prepare()

    def test_oversized_patch(self):
        self.proposal["replacement"] = "#" * 40000

        with self.assertRaises(ValueError):
            self.prepare()

    def test_no_progress(self):
        self.proposal["replacement"] = "value = 1\n"

        with self.assertRaises(ValueError):
            self.prepare()


if __name__ == "__main__":
    unittest.main()
