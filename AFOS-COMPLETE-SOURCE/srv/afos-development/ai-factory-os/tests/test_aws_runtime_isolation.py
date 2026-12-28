import tempfile
import unittest
from pathlib import Path

from ai_factory.workspace import allowed, files, inventory


class AWSRuntimeIsolationTests(unittest.TestCase):

    def test_aws_runtime_name_rejected(self):
        self.assertFalse(allowed(".aws"))

    def test_aws_runtime_import_skipped(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            (root / "safe.txt").write_text("safe")
            (root / ".AWS").mkdir()
            (root / ".AWS/config").write_text("offline fixture")

            self.assertEqual(
                set(inventory(root, importing=True)),
                {"safe.txt"}
            )

    def test_aws_runtime_workspace_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            (root / ".aws").mkdir()

            with self.assertRaisesRegex(
                ValueError, "disallowed_workspace_entry"
            ):
                files(root)
