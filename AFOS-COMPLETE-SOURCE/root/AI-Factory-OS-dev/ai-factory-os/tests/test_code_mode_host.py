import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from ai_factory.runner import CodexRunner


class CodeModeHostTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.root = Path(self.tmp.name)

        self.binary = self.root / "codex"
        self.binary.write_bytes(b"\x7fELFfixture")
        self.binary.chmod(0o755)

        self.host = self.root / "codex-code-mode-host"

        self.runner = CodexRunner(
            SimpleNamespace(codex_binary=str(self.binary)),
            None,
            None
        )

    def create_host(self):
        self.host.write_bytes(b"\x7fELFfixture")
        self.host.chmod(0o755)

    def test_companion_mounted_readonly(self):
        self.create_host()

        mounts = self.runner._native_mounts()

        self.assertEqual(
            mounts[-3:],
            [
                "--ro-bind",
                str(self.host),
                "/agent/codex-code-mode-host"
            ]
        )

    def test_legacy_binary_without_companion(self):
        self.assertEqual(
            self.runner._native_mounts(),
            [
                "--ro-bind",
                str(self.binary),
                "/agent/codex"
            ]
        )

    def test_writable_companion_rejected(self):
        self.create_host()
        self.host.chmod(0o777)

        with self.assertRaisesRegex(
            ValueError, "unsafe_code_mode_host"
        ):
            self.runner._native_mounts()

    def test_symlink_companion_rejected(self):
        self.host.symlink_to(self.binary)

        with self.assertRaisesRegex(
            ValueError, "unsafe_code_mode_host"
        ):
            self.runner._native_mounts()
