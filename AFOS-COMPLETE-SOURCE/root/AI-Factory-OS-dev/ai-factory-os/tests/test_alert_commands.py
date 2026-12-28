import tempfile
import unittest

from ai_factory.store import Store
from ai_factory.alert_commands import read_alert_command
from ai_factory.telegram_commands import read_command


class AlertCommandsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)

    def command(self, name, task_id=None):
        with self.store.tx() as c:
            return read_alert_command(
                self.store, c, name, task_id
            )

    def test_alerts(self):
        self.assertTrue(self.command("/alerts"))

    def test_notifications(self):
        self.assertTrue(self.command("/notifications"))

    def test_report(self):
        self.assertTrue(self.command("/report"))

    def test_api_check(self):
        self.assertTrue(self.command("/api_check"))

    def test_unknown_command(self):
        self.assertIsNone(self.command("/unknown"))

    def test_task_argument_rejected(self):
        self.assertIsNone(
            self.command("/alerts", 1)
        )

    def test_raw_message_not_exported(self):
        with self.store.tx() as c:
            self.store.event(
                c, None, "api_blocked",
                "SENSITIVE_TEST_MARKER", True,
            )

        result = "\n".join(self.command("/alerts"))
        self.assertNotIn("SENSITIVE_TEST_MARKER", result)

    def test_unknown_outcome_not_exported(self):
        with self.store.tx() as c:
            self.store.put(
                c, "api_recovery:schedule",
                '{"outcome":"SENSITIVE_TEST_MARKER"}',
            )

        result = "\n".join(self.command("/api_check"))
        self.assertNotIn("SENSITIVE_TEST_MARKER", result)

    def test_api_blocked(self):
        with self.store.tx() as c:
            self.store.put(c, "api_reason", "quota")

        self.assertIn(
            "Bị chặn",
            "\n".join(self.command("/api_check")),
        )

    def test_no_api_requests(self):
        for command in (
            "/alerts", "/report",
            "/notifications", "/api_check",
        ):
            self.command(command)

        self.assertEqual(
            self.store.read("SELECT * FROM api_requests"),
            [],
        )

    def test_telegram_integration(self):
        with self.store.tx() as c:
            result = read_command(
                self.store, c, "/alerts", None
            )

        self.assertTrue(result)


if __name__ == "__main__":
    unittest.main()
