import tempfile
import unittest
from pathlib import Path

from ai_factory.repair_locations import locate_changes
from ai_factory.patch_promotion import digest_inventory
from ai_factory.workspace import inventory


class RepairLocationsTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        root = Path(temp.name)
        self.old = root / "old"
        self.new = root / "new"

        for folder in (self.old, self.new):
            (folder / "src").mkdir(parents=True)
            (folder / "tests").mkdir()

            for name in ("a", "b"):
                (folder / "src" / (name + ".py")).write_text(
                    "value = 1\n"
                )

            (folder / "tests/test_a.py").write_text(
                "# protected\n"
            )

        self.baseline = inventory(self.old)
        self.allowed = {
            "src/a.py", "src/b.py"
        }

    def locate(self, **overrides):
        current = inventory(self.new)

        options = {
            "baseline": self.baseline,
            "current": current,
            "allowed_paths": self.allowed,
            "checkpoint": digest_inventory(current),
        }

        options.update(overrides)

        return locate_changes(
            self.new, self.old, **options
        )

    def change(self, name="a", text="value = 2\n"):
        (self.new / "src" / (name + ".py")).write_text(
            text
        )

    def test_unchanged(self):
        self.assertEqual(self.locate(), {})

    def test_one_file(self):
        self.change()

        self.assertEqual(
            self.locate(),
            {"src/a.py": {"lines": [1]}},
        )

    def test_two_files(self):
        self.change("a")
        self.change("b")

        self.assertEqual(
            set(self.locate()),
            self.allowed,
        )

    def test_checkpoint_mismatch(self):
        with self.assertRaises(ValueError):
            self.locate(checkpoint="0" * 64)

    def test_stale_inventory(self):
        self.change()

        with self.assertRaises(ValueError):
            self.locate(
                current=self.baseline,
                checkpoint=digest_inventory(
                    self.baseline
                ),
            )

    def test_snapshot_changed(self):
        (self.old / "src/a.py").write_text(
            "value = 99\n"
        )

        with self.assertRaises(ValueError):
            self.locate()

    def test_unauthorized_change(self):
        self.change("b")

        with self.assertRaises(ValueError):
            self.locate(
                allowed_paths={"src/a.py"}
            )

    def test_protected_test(self):
        (self.new / "tests/test_a.py").write_text(
            "# changed\n"
        )

        with self.assertRaises(ValueError):
            self.locate()

    def test_removed_source(self):
        (self.new / "src/a.py").unlink()

        with self.assertRaises(ValueError):
            self.locate()

    def test_empty_source(self):
        self.change(text="")

        with self.assertRaises(ValueError):
            self.locate()

    def test_large_source(self):
        self.change(text="x" * 262145)

        with self.assertRaises(ValueError):
            self.locate()

    def test_line_limit(self):
        self.change(text="x\n" * 4001)

        with self.assertRaises(ValueError):
            self.locate()

    def test_no_workspace_mutation(self):
        self.change()

        before = inventory(self.new)
        self.locate()

        self.assertEqual(
            inventory(self.new), before
        )

        self.assertEqual(
            inventory(self.old), self.baseline
        )
