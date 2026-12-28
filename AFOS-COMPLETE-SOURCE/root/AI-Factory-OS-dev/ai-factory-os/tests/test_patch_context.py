import json
import tempfile
import unittest

from pathlib import Path

from ai_factory.patch_context import extract_context
from ai_factory.provider import ProviderError
from ai_factory.workspace import inventory


class PatchContextTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name)
        (self.root / "src").mkdir()

        self.path = "src/example.py"
        self.source = self.root / self.path

        self.source.write_text(
            "class Example:\n"
            "    def first(self):\n"
            "        return 1\n"
            "\n"
            "    def second(self):\n"
            "        return 2\n"
            "\n"
            "def outside():\n"
            "    return 3\n"
        )

        self.baseline = inventory(self.root)

    def extract(self, **options):
        defaults = {
            "expected_inventory": self.baseline,
            "allowed_paths": {self.path},
        }

        defaults.update(options)

        return extract_context(
            self.root,
            self.path,
            **defaults,
        )

    def test_named_method(self):
        result = self.extract(
            symbols=["Example.first"]
        )

        self.assertEqual(
            result["fragments"][0]["source"],
            "    def first(self):\n"
            "        return 1\n",
        )

    def test_line_selection(self):
        result = self.extract(lines=[6])

        self.assertEqual(
            result["fragments"][0]["name"],
            "Example.second",
        )

    def test_multiple_symbols(self):
        result = self.extract(
            symbols=["Example.first", "outside"]
        )

        self.assertEqual(
            len(result["fragments"]), 2
        )

    def test_deduplication(self):
        result = self.extract(
            symbols=["Example.first"],
            lines=[3],
        )

        self.assertEqual(
            len(result["fragments"]), 1
        )

    def test_unknown_symbol(self):
        with self.assertRaises(ValueError):
            self.extract(symbols=["missing"])

    def test_unauthorized_path(self):
        with self.assertRaises(ValueError):
            self.extract(
                symbols=["outside"],
                allowed_paths=set(),
            )

    def test_invalid_line(self):
        with self.assertRaises(ValueError):
            self.extract(lines=[999])

    def test_boolean_line(self):
        with self.assertRaises(ValueError):
            self.extract(lines=[True])

    def test_empty_selection(self):
        with self.assertRaises(ValueError):
            self.extract()

    def test_selection_limit(self):
        with self.assertRaises(ValueError):
            self.extract(lines=[1, 2, 3, 4, 5])

    def test_changed_workspace(self):
        self.source.write_text("value = 9\n")

        with self.assertRaises(ValueError):
            self.extract(lines=[1])

    def test_no_write(self):
        self.extract(symbols=["outside"])

        self.assertEqual(
            inventory(self.root),
            self.baseline,
        )

    def test_large_source(self):
        self.source.write_text(
            "# padding\n" * 6000
            + "def target():\n"
            + "    return 1\n"
        )

        self.baseline = inventory(self.root)

        result = self.extract(symbols=["target"])

        self.assertGreater(
            self.source.stat().st_size, 16384
        )

        self.assertLess(
            len(json.dumps(result).encode()), 1000
        )

    def test_budget_exceeded(self):
        with self.assertRaises(ValueError):
            self.extract(
                symbols=["Example.first"],
                budget=256,
            )

    def test_secret_export_denied(self):
        self.source.write_text(
            "def target():\n"
            "    return 'fixture-sensitive-value'\n"
        )

        self.baseline = inventory(self.root)

        with self.assertRaises(ProviderError):
            self.extract(
                symbols=["target"],
                known_secrets=(
                    "fixture-sensitive-value",
                ),
            )

    def test_large_function_window(self):
        self.source.write_text(
            "def target():\n"
            + "    value = 1\n" * 100
            + "    return value\n"
        )

        self.baseline = inventory(self.root)

        result = self.extract(lines=[50])
        fragment = result["fragments"][0]

        self.assertTrue(fragment["partial"])

        self.assertLessEqual(
            fragment["end"] - fragment["start"] + 1,
            40,
        )
