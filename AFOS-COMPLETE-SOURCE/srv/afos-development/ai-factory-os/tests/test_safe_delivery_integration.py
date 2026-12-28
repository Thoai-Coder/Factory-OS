import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from ai_factory.config import Config
from ai_factory.recovery_config import RecoveryConfig
from ai_factory.recovery_runtime import build_recovery
from ai_factory.store import Store
from ai_factory.telegram import Telegram


class SafeDeliveryIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)

        self.telegram = Telegram.__new__(Telegram)
        self.telegram.store = self.store
        self.telegram._send = Mock(return_value=True)

    def emit(self, kind, message):
        with self.store.tx() as c:
            self.store.event(
                c, None, kind, message, True
            )

    def delivered(self):
        self.telegram.flush()
        return self.telegram._send.call_args.args[0]

    def test_raw_api_error_not_delivered(self):
        self.emit("api_blocked", "FAKE_API_SECRET")
        text = self.delivered()
        self.assertNotIn("FAKE_API_SECRET", text)
        self.assertIn("/api_check", text)

    def test_unknown_event_not_delivered_raw(self):
        self.emit("FAKE_SECRET_KIND", "FAKE_SECRET_BODY")
        text = self.delivered()
        self.assertNotIn("FAKE_SECRET_KIND", text)
        self.assertNotIn("FAKE_SECRET_BODY", text)

    def test_command_reply_preserved(self):
        self.emit("telegram_reply", "Hướng dẫn sử dụng")
        self.assertIn(
            "Hướng dẫn sử dụng",
            self.delivered(),
        )

    def test_progress_notification(self):
        self.emit("monitor_progress", "FAKE_RAW_DATA")
        text = self.delivered()
        self.assertIn("/progress", text)
        self.assertNotIn("FAKE_RAW_DATA", text)

    def test_report_notification(self):
        self.emit("monitor_summary", "FAKE_RAW_DATA")
        self.assertIn("/report", self.delivered())

    def test_delivery_persisted(self):
        self.emit("api_blocked", "test")
        self.telegram.flush()
        self.telegram.flush()
        self.assertEqual(
            self.telegram._send.call_count, 1
        )

    def test_failed_delivery_retained(self):
        self.emit("api_blocked", "test")
        self.telegram._send.return_value = False
        self.telegram.flush()

        rows = self.store.read(
            "SELECT sent,dead,attempts FROM outbox"
        )

        self.assertIsNone(rows[0]["sent"])
        self.assertEqual(rows[0]["dead"], 0)
        self.assertEqual(rows[0]["attempts"], 1)

    def test_recovery_disabled_by_default(self):
        self.assertFalse(
            Config().recovery.paid_probe_enabled()
        )

    def test_recovery_config_invalid_type(self):
        with self.assertRaises(ValueError):
            Config(recovery={})

    def test_recovery_config_load(self):
        path = Path(self.tmp.name) / "test.toml"
        path.write_text(
            "[recovery]\n"
            "enabled = true\n"
            "paid_probe_authorized = false\n"
            "max_paid_probes_per_day = 0\n"
        )

        cfg = Config.load(path)
        self.assertTrue(cfg.recovery.enabled)
        self.assertFalse(
            cfg.recovery.paid_probe_enabled()
        )

    def test_unknown_recovery_setting(self):
        path = Path(self.tmp.name) / "test.toml"
        path.write_text(
            "[recovery]\n"
            "unknown_setting = true\n"
        )

        with self.assertRaises(ValueError):
            Config.load(path)

    def test_disabled_recovery_not_constructed(self):
        controller = SimpleNamespace(
            cfg=Config(),
            store=self.store,
        )

        self.assertIsNone(
            build_recovery(
                controller, RecoveryConfig()
            )
        )

    def test_mock_mode_never_builds_paid_recovery(self):
        controller = SimpleNamespace(
            cfg=Config(),
            store=self.store,
        )

        self.assertIsNone(
            build_recovery(
                controller,
                RecoveryConfig(True, True, 1),
            )
        )

    def test_unauthorized_probe_limit_denied(self):
        with self.assertRaises(ValueError):
            RecoveryConfig(True, False, 1)


if __name__ == "__main__":
    unittest.main()
