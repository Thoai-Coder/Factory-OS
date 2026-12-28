from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ai_factory.config import Config
from ai_factory.runner import CodexRunner


class CodexPreflightTests(unittest.TestCase):
    """Simulated process outcomes; native staging acceptance is separate."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="af-preflight-")
        self.addCleanup(tmp.cleanup)
        self.workspace = Path(tmp.name)
        binary = self.workspace / "codex"
        binary.write_bytes(b"\x7fELFfixture")
        self.runner = CodexRunner(Config(codex_binary=str(binary)), None, None)

    def test_version_success_does_not_hide_tool_sandbox_failure(self):
        for failed in ((1, b"no /proc/self/exe", ""),
                       (0, b"", "timeout")):
            with self.subTest(failed=failed), \
                 patch("ai_factory.runner.sandbox_args", return_value=["bwrap"]), \
                 patch("ai_factory.runner.bounded_process",
                       side_effect=[(0, b"", ""), (0, b"codex 0.180.0", ""), failed]) as run:
                with self.assertRaisesRegex(ValueError, "^codex_tool_sandbox_unavailable$"):
                    self.runner.preflight(self.workspace)
                self.assertEqual(run.call_count, 3)
                command = run.call_args.args[0]
                self.assertEqual(command[-4:],
                                 ["/agent/codex", "sandbox", "--", "/usr/bin/true"])
                self.assertNotIn("exec", command)
                self.assertEqual(run.call_args.kwargs["timeout"], 10)
                self.assertEqual(run.call_args.kwargs["limit"], 4096)

    def test_isolation_failure_stops_before_codex(self):
        with patch("ai_factory.runner.sandbox_args", return_value=["bwrap"]), \
             patch("ai_factory.runner.bounded_process", return_value=(1, b"", "")) as run:
            with self.assertRaisesRegex(ValueError, "^linux_isolation_unavailable$"):
                self.runner.preflight(self.workspace)
            self.assertEqual(run.call_count, 1)

    def test_native_version_and_tool_sandbox_success(self):
        with patch("ai_factory.runner.sandbox_args", return_value=["bwrap"]), \
             patch("ai_factory.runner.bounded_process", return_value=(0, b"", "")) as run:
            self.runner.preflight(self.workspace)
            self.assertEqual(run.call_count, 3)
