import tempfile
import unittest
from pathlib import Path

from ai_factory.workspace import allowed, files, inventory


class WorkspaceCaseIsolationTests(unittest.TestCase):

    def test_uppercase_staging_rejected(self):
        self.assertFalse(allowed(".STAGING"))

    def test_mixed_case_import_skipped(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            (root / "safe.txt").write_text("safe")
            (root / ".Staging").mkdir()
            (root / ".Staging/runtime.txt").write_text("runtime")

            self.assertEqual(
                set(inventory(root, importing=True)),
                {"safe.txt"}
            )

    def test_uppercase_codex_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            (root / ".CODEX").mkdir()

            with self.assertRaisesRegex(
                ValueError, "disallowed_workspace_entry"
            ):
                files(root)
