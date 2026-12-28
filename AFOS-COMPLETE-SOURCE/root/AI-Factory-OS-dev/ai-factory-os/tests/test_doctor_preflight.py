"""Mocked local preflight diagnostics; no native or live acceptance claims."""
from dataclasses import replace
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ai_factory.config import Config
from ai_factory.diagnostics import doctor
from ai_factory.store import Store


class DoctorPreflightTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="af-doctor-")
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        key = Path(self.tmp.name) / "fixture-key"
        key.write_text("offline-fixture-only")
        key.chmod(0o600)
        binary = Path(self.tmp.name) / "fixture-codex"
        binary.write_bytes(b"\x7fELFoffline-fixture-only")
        self.cfg = replace(Config(), mode="orimise", engine="codex", key_file=str(key),
                           codex_binary=str(binary))
        meta = key.lstat()
        self.key_meta = SimpleNamespace(st_mode=meta.st_mode, st_uid=995, st_size=meta.st_size)

    def report(self, error=None):
        # Keep all other readiness gates passing so a failed native check must
        # itself prevent startup. No executable or network calls are made.
        with patch("ai_factory.diagnostics.os.geteuid", return_value=995), \
             patch("ai_factory.diagnostics.Path.lstat", return_value=self.key_meta), \
             patch("ai_factory.diagnostics.bounded_process", return_value=(0, b"", "")), \
             patch("ai_factory.diagnostics.CodexRunner.preflight", side_effect=error), \
             patch("ai_factory.provider.Orimise.send", side_effect=AssertionError("network forbidden")), \
             patch("ai_factory.telegram.Telegram._request", side_effect=AssertionError("Telegram forbidden")):
            return doctor(self.cfg, self.store)

    def test_known_preflight_failure_codes_remain_actionable_and_block_startup(self):
        for reason in ("linux_isolation_unavailable", "sandboxed_codex_unavailable",
                       "codex_tool_sandbox_unavailable"):
            with self.subTest(reason=reason):
                report = self.report(ValueError(reason))
                native = next(c for c in report["checks"] if c["name"] == "sandboxed_codex")
                self.assertEqual(native["status"], "FAIL")
                self.assertEqual(native["reason"], reason)
                self.assertFalse(report["ready_for_bounded_live_probe"])
                self.assertEqual(report["network_requests"], 0)
                self.assertEqual(report["live_acceptance"], "NOT_RUN")

    def test_unknown_and_os_errors_are_redacted_and_block_startup(self):
        for error in (ValueError("private-token-body"),
                      ValueError("linux_isolation_unavailable: private-token-body"),
                      ValueError("linux_isolation_unavailable", "private-token-body"),
                      OSError("codex_tool_sandbox_unavailable"),
                      OSError("private-token-body")):
            with self.subTest(error=type(error).__name__, args=error.args):
                report = self.report(error)
                native = next(c for c in report["checks"] if c["name"] == "sandboxed_codex")
                self.assertEqual(native["reason"], "native_codex_or_isolation_unavailable")
                self.assertFalse(report["ready_for_bounded_live_probe"])
                self.assertNotIn("private-token-body", json.dumps(report))

    def test_mocked_preflight_success_can_pass_local_readiness_only(self):
        report = self.report()
        self.assertTrue(report["ready_for_bounded_live_probe"])
        self.assertEqual(report["live_acceptance"], "NOT_RUN")


    def test_systemd_credential_metadata(self):
        import stat

        key = Path(self.cfg.key_file)
        self.cfg = replace(
            self.cfg,
            mode="nghimmo",
            base_url="https://api.nghimmo.com/v1",
            model="gpt-6.3-astra",
        )

        self.key_meta = SimpleNamespace(
            st_mode=stat.S_IFREG | 0o440,
            st_uid=0,
            st_size=16,
        )

        with patch.dict("os.environ", {
            "CREDENTIALS_DIRECTORY": str(key.parent)
        }):
            report = self.report()
            self.assertTrue(report["ready_for_bounded_live_probe"])
            self.assertEqual(report["network_requests"], 0)

        with patch.dict("os.environ", {
            "CREDENTIALS_DIRECTORY": str(key.parent / "other")
        }):
            report = self.report()
            self.assertFalse(report["ready_for_bounded_live_probe"])

        with patch.dict("os.environ", {
            "CREDENTIALS_DIRECTORY": str(key.parent)
        }):
            self.key_meta.st_mode = stat.S_IFREG | 0o444
            self.assertFalse(
                self.report()["ready_for_bounded_live_probe"]
            )

            self.key_meta.st_mode = stat.S_IFLNK | 0o440
            self.assertFalse(
                self.report()["ready_for_bounded_live_probe"]
            )
