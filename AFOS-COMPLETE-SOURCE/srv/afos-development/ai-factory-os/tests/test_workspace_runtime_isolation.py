
import tempfile
import unittest
from pathlib import Path
from ai_factory.workspace import allowed, files, inventory


class WorkspaceRuntimeIsolationTests(unittest.TestCase):

    def test_staging_name_is_disallowed(self):
        self.assertFalse(allowed(".staging"))

    def test_import_skips_runtime_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "safe.txt").write_text("safe")
            (root / ".staging").mkdir()
            (root / ".staging/runtime.txt").write_text("runtime")

            self.assertEqual(
                set(inventory(root, importing=True)),
                {"safe.txt"}
            )

    def test_workspace_rejects_runtime_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".staging").mkdir()

            with self.assertRaisesRegex(
                ValueError, "disallowed_workspace_entry"
            ):
                files(root)
