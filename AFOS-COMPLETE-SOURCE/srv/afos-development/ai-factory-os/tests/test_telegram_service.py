import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from ai_factory.store import Store
from ai_factory.telegram_service import (
    TelegramService,
    telegram_lock,
)


class TelegramServiceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)

        self.root = Path(tmp.name)
        self.store = Store(self.root)
        self.notifier = Mock()
        self.now = 100

        self.service = TelegramService(
            self.store,
            self.notifier,
            100,
            clock=lambda: self.now,
            sleeper=Mock(),
        )

        self.service.monitor = Mock()
        self.service.alerts = Mock()

    def setting(self, key):
        return self.store.setting(
            "telegram_service:" + key
        )

    def test_poll(self):
        self.service.tick()
        self.notifier.poll.assert_called_once()

    def test_flush(self):
        self.service.tick()
        self.notifier.flush.assert_called_once()

    def test_monitor(self):
        self.service.tick()
        self.service.monitor.tick.assert_called_once()

    def test_alerts(self):
        self.service.tick()
        self.service.alerts.tick.assert_called_once()

    def test_monitor_interval(self):
        self.service.tick()
        self.now += 2
        self.service.tick()

        self.service.monitor.tick.assert_called_once()
        self.assertEqual(
            self.notifier.poll.call_count, 2
        )

    def test_monitor_next_interval(self):
        self.service.tick()
        self.now += 30
        self.service.tick()

        self.assertEqual(
            self.service.monitor.tick.call_count, 2
        )

    def test_api_block_does_not_stop_telegram(self):
        with self.store.tx() as c:
            self.store.put(c, "api_reason", "quota")

        self.service.tick()
        self.notifier.poll.assert_called_once()
        self.notifier.flush.assert_called_once()

    def test_global_pause_does_not_stop_telegram(self):
        with self.store.tx() as c:
            self.store.put(c, "paused", 1)

        self.service.tick()
        self.notifier.poll.assert_called_once()

    def test_poll_failure_does_not_stop_flush(self):
        self.notifier.poll.side_effect = OSError()

        self.service.tick()

        self.notifier.flush.assert_called_once()
        self.assertEqual(self.setting("poll"), "error")

    def test_monitor_failure_does_not_stop_poll(self):
        self.service.monitor.tick.side_effect = (
            RuntimeError()
        )

        self.service.tick()

        self.notifier.poll.assert_called_once()
        self.assertEqual(
            self.setting("monitor"), "error"
        )

    def test_alert_failure_does_not_stop_poll(self):
        self.service.alerts.tick.side_effect = (
            RuntimeError()
        )

        self.service.tick()
        self.notifier.poll.assert_called_once()

    def test_flush_failure(self):
        self.notifier.flush.side_effect = OSError()

        self.service.tick()
        self.assertEqual(self.setting("flush"), "error")

    def test_no_exception_text_saved(self):
        self.notifier.poll.side_effect = RuntimeError(
            "SENSITIVE_TEST_MARKER"
        )

        self.service.tick()

        rows = self.store.read(
            "SELECT * FROM settings"
        )

        self.assertNotIn(
            "SENSITIVE_TEST_MARKER", str(rows)
        )

    def test_heartbeat(self):
        self.service.tick()
        self.assertTrue(self.setting("heartbeat"))

    def test_stop(self):
        self.service.stop()

        self.assertEqual(
            self.service.tick(), "stopped"
        )

        self.notifier.poll.assert_not_called()

    def test_no_model_requests(self):
        self.service.tick()

        self.assertEqual(
            self.store.read(
                "SELECT * FROM api_requests"
            ),
            [],
        )

    def test_lock_exclusive(self):
        with telegram_lock(self.root):
            with self.assertRaises(BlockingIOError):
                with telegram_lock(self.root):
                    pass

    def test_lock_released(self):
        with telegram_lock(self.root):
            pass

        with telegram_lock(self.root):
            pass

    def test_symlink_lock_denied(self):
        target = self.root / "target"
        target.write_text("unchanged")

        lock = self.root / "telegram-service.lock"
        lock.symlink_to(target)

        with self.assertRaises(OSError):
            with telegram_lock(self.root):
                pass

        self.assertEqual(
            target.read_text(), "unchanged"
        )

    def test_root_denied(self):
        with patch(
            "ai_factory.telegram_service.os.geteuid",
            return_value=0,
        ):
            with self.assertRaises(RuntimeError):
                self.service.run(self.root)

    def test_run_registers_menu(self):
        self.notifier.poll.side_effect = (
            self.service.stop
        )

        self.service.run(self.root)

        self.notifier.register_commands.assert_called_once()
        self.assertEqual(
            self.setting("status"), "stopped"
        )

    def test_invalid_interval(self):
        with self.assertRaises(ValueError):
            TelegramService(
                self.store, self.notifier, 100,
                interval=0,
            )

    def test_invalid_monitor_interval(self):
        with self.assertRaises(ValueError):
            TelegramService(
                self.store, self.notifier, 100,
                monitor_interval=0,
            )


if __name__ == "__main__":
    unittest.main()
