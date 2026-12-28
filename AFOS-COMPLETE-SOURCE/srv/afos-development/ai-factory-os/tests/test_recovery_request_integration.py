import tempfile
import unittest

from types import SimpleNamespace
from unittest.mock import Mock

from ai_factory.store import Store
from ai_factory.telegram import Telegram
from ai_factory.controller import Controller
from ai_factory.recovery_config import RecoveryConfig
from ai_factory.recovery_requests import (
    load_request,
    request_check,
)


class RecoveryIntegrationTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.store = Store(self.tmp.name)
        self.now = 1800000000
        self.store.clock = lambda: self.now

        self.cfg = SimpleNamespace(
            owner_id=123,
            max_attempts=3,
            max_requests_per_day=10,
            recovery=RecoveryConfig(
                enabled=True,
                paid_probe_authorized=True,
                max_paid_probes_per_day=2,
            ),
        )

        self.bot = Telegram.__new__(Telegram)
        self.bot.cfg = self.cfg
        self.bot.store = self.store

        self.controller = Controller.__new__(
            Controller
        )

        self.controller.store = self.store
        self.controller.cfg = self.cfg
        self.controller.stopping = False
        self.controller.heartbeat = Mock()
        self.controller.maintenance = Mock(
            return_value=True
        )

        self.recovery = Mock()
        self.recovery.tick.return_value = "waiting"

        self.controller._recovery_coordinator = (
            self.recovery
        )

        with self.store.tx() as c:
            self.store.put(c, "api_reason", "quota")
            self.store.put(
                c, "api_until", self.now+86400
            )

            for key in (
                "recovery:emergency_stop",
                "recovery:security_blocked",
                "recovery:approval_pending",
            ):
                self.store.put(c, key, 0)

    def consume(
        self, uid=1, sender=123,
        chat=123, chat_type="private"
    ):
        self.bot._consume({
            "update_id": uid,
            "message": {
                "from": {"id": sender},
                "chat": {
                    "id": chat,
                    "type": chat_type,
                },
                "text": "/api_check",
            },
        })

    def pending(self):
        with self.store.tx() as c:
            data = load_request(self.store, c)

        return bool(data and data["pending"])

    def setting(self, key, value):
        with self.store.tx() as c:
            self.store.put(c, key, value)

    def replies(self):
        return self.store.read(
            "SELECT message FROM events "
            "WHERE kind='telegram_reply'"
        )

    def test_owner_queues_request(self):
        self.consume()
        self.assertTrue(self.pending())

    def test_owner_receives_ack(self):
        self.consume()
        self.assertIn(
            "Đã tiếp nhận",
            self.replies()[0]["message"],
        )

    def test_wrong_owner_denied(self):
        self.consume(sender=999)
        self.assertFalse(self.pending())
        self.assertEqual(self.replies(), [])

    def test_wrong_chat_denied(self):
        self.consume(chat=999)
        self.assertFalse(self.pending())

    def test_group_denied(self):
        self.consume(chat_type="group")
        self.assertFalse(self.pending())

    def test_duplicate_update(self):
        self.consume()
        self.consume()
        self.assertEqual(len(self.replies()), 1)

    def test_rate_limited(self):
        self.consume()
        self.consume(uid=2)
        self.assertIn(
            "60 giây",
            self.replies()[-1]["message"],
        )

    def test_disabled_config(self):
        self.cfg.recovery = RecoveryConfig()
        self.consume()
        self.assertFalse(self.pending())

    def test_security_blocked(self):
        self.setting(
            "recovery:security_blocked", 1
        )
        self.consume()
        self.assertFalse(self.pending())

    def test_emergency_blocked(self):
        self.setting(
            "recovery:emergency_stop", 1
        )
        self.consume()
        self.assertFalse(self.pending())

    def test_controller_manual_dispatch(self):
        self.consume()

        self.assertEqual(
            self.controller.tick(), "api_wait"
        )

        self.recovery.tick.assert_called_once_with(
            manual=True
        )

        self.assertFalse(self.pending())

    def test_controller_automatic_dispatch(self):
        self.controller.tick()
        self.recovery.tick.assert_called_once_with()

    def test_manual_request_consumed_once(self):
        self.consume()
        self.controller.tick()
        self.recovery.reset_mock()
        self.controller.tick()
        self.recovery.tick.assert_called_once_with()

    def test_recovered_outcome(self):
        self.consume()
        self.recovery.tick.return_value = "recovered"

        self.assertEqual(
            self.controller.tick(), "api_recovered"
        )

    def test_controller_stopping(self):
        self.consume()
        self.controller.stopping = True
        self.controller.tick()
        self.recovery.tick.assert_not_called()

    def test_controller_paused(self):
        self.consume()
        self.setting("paused", 1)

        self.assertEqual(
            self.controller.tick(), "paused"
        )

        self.recovery.tick.assert_not_called()

    def test_disk_gate(self):
        self.consume()
        self.controller.maintenance.return_value = False

        self.assertEqual(
            self.controller.tick(), "disk_wait"
        )

        self.recovery.tick.assert_not_called()

    def test_missing_coordinator(self):
        self.consume()
        self.controller._recovery_coordinator = None

        self.assertEqual(
            self.controller.tick(), "api_wait"
        )

        self.assertTrue(self.pending())

    def test_expired_manual_request(self):
        self.consume()
        self.now += 901
        self.controller.tick()

        self.recovery.tick.assert_called_once_with()

    def test_changed_incident(self):
        self.consume()
        self.setting("api_reason", "auth")
        self.controller.tick()

        self.recovery.tick.assert_called_once_with()

    def test_no_api_from_telegram(self):
        self.consume()
        self.recovery.tick.assert_not_called()

        self.assertEqual(
            self.store.read(
                "SELECT * FROM api_requests"
            ),
            [],
        )

    def test_gate_not_cleared_by_command(self):
        self.consume()

        self.assertEqual(
            self.store.setting("api_reason"),
            "quota",
        )

    def test_no_task_created(self):
        self.consume()

        self.assertEqual(
            self.store.read("SELECT * FROM tasks"),
            [],
        )

    def test_restart_preserves_request(self):
        self.consume()

        reopened = Store(self.tmp.name)
        reopened.clock = lambda: self.now

        self.controller.store = reopened
        self.controller.tick()

        self.recovery.tick.assert_called_once_with(
            manual=True
        )


if __name__ == "__main__":
    unittest.main()
