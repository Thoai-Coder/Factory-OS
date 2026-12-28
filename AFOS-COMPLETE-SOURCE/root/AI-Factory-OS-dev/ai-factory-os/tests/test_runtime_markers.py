import tempfile
import unittest
from pathlib import Path

from ai_factory.runner import (
    RUNTIME_MARKERS,
    absent_runtime_markers,
    cleanup_runtime_markers
)

from ai_factory.workspace import inventory


class RuntimeMarkerTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_new_empty_markers_removed(self):
        absent = absent_runtime_markers(self.root)

        for name in RUNTIME_MARKERS:
            (self.root / name).mkdir(mode=0o700)

        cleanup_runtime_markers(self.root, absent)

        for name in RUNTIME_MARKERS:
            self.assertFalse((self.root / name).exists())

        self.assertEqual(inventory(self.root), {})

    def test_candidate_source_preserved(self):
        file = self.root / "calculator.py"
        file.write_text("def add(a,b): return a+b")

        before = inventory(self.root)
        absent = absent_runtime_markers(self.root)

        (self.root / ".git").mkdir(mode=0o700)
        (self.root / ".codex").mkdir(mode=0o700)

        cleanup_runtime_markers(self.root, absent)

        self.assertEqual(inventory(self.root), before)

    def test_preexisting_marker_not_removed(self):
        path = self.root / ".git"
        path.mkdir(mode=0o700)

        absent = absent_runtime_markers(self.root)

        cleanup_runtime_markers(self.root, absent)

        self.assertTrue(path.is_dir())

        with self.assertRaisesRegex(
            ValueError, "disallowed_workspace_entry"
        ):
            inventory(self.root)

    def test_nonempty_marker_rejected(self):
        absent = absent_runtime_markers(self.root)

        path = self.root / ".codex"
        path.mkdir(mode=0o700)
        file = path / "fixture.txt"
        file.write_text("preserve me")

        with self.assertRaisesRegex(
            ValueError, "unsafe_runtime_marker"
        ):
            cleanup_runtime_markers(self.root, absent)

        self.assertEqual(file.read_text(), "preserve me")

    def test_symlink_marker_rejected(self):
        absent = absent_runtime_markers(self.root)

        target = self.root / "target"
        target.mkdir(mode=0o700)

        link = self.root / ".git"
        link.symlink_to(target, target_is_directory=True)

        with self.assertRaisesRegex(
            ValueError, "unsafe_runtime_marker"
        ):
            cleanup_runtime_markers(self.root, absent)

        self.assertTrue(link.is_symlink())
        self.assertTrue(target.is_dir())

    def test_missing_markers_are_safe(self):
        absent = absent_runtime_markers(self.root)

        cleanup_runtime_markers(self.root, absent)

        self.assertEqual(inventory(self.root), {})
