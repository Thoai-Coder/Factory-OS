import tempfile
import unittest

from ai_factory.store import Store
from ai_factory.telegram_safety import safety_report
from ai_factory.telegram_commands import menu, help_pages


class TelegramSafetyTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.store = Store(
            self.tmp.name,
            clock=lambda: 1800000000,
        )

        with self.store.tx() as c:
            for key in (
                "recovery:emergency_stop",
                "recovery:security_blocked",
                "recovery:approval_pending",
            ):
                self.store.put(c, key, 0)

    def report(self):
        with self.store.tx() as c:
            return safety_report(self.store, c)

    def put(self, key, value):
        with self.store.tx() as c:
            self.store.put(c, key, value)

    def test_normal_report(self):
        self.assertIn(
            "Khóa an toàn không cản trở",
            self.report(),
        )

    def test_emergency_stop(self):
        self.put("recovery:emergency_stop", 1)

        self.assertIn(
            "Dừng khẩn cấp: ĐANG KHÓA",
            self.report(),
        )

    def test_security_lock(self):
        self.put("recovery:security_blocked", 1)

        self.assertIn(
            "Khóa bảo mật: ĐANG KHÓA",
            self.report(),
        )

    def test_approval_lock(self):
        self.put("recovery:approval_pending", 1)

        self.assertIn(
            "Chờ phê duyệt: ĐANG KHÓA",
            self.report(),
        )

    def test_paused(self):
        self.put("paused", 1)

        self.assertIn(
            "Tạm dừng hệ thống: Có",
            self.report(),
        )

    def test_api_blocked(self):
        self.put("api_reason", "quota")

        self.assertIn(
            "Cổng API: Đang chặn",
            self.report(),
        )

    def test_invalid_state_fails_closed(self):
        self.put(
            "recovery:security_blocked", "unknown"
        )

        self.assertIn(
            "Khóa bảo mật: ĐANG KHÓA",
            self.report(),
        )

    def test_missing_state_fails_closed(self):
        with tempfile.TemporaryDirectory() as root:
            store = Store(root)

            with store.tx() as c:
                report = safety_report(store, c)

            self.assertEqual(
                report.count("ĐANG KHÓA"), 3
            )

    def test_security_state_not_exposed(self):
        self.put(
            "recovery:security_blocked",
            "synthetic-private-value",
        )

        self.assertNotIn(
            "synthetic-private-value",
            self.report(),
        )

    def test_raw_api_reason_not_exposed(self):
        self.put(
            "api_reason", "synthetic-private-reason"
        )

        self.assertNotIn(
            "synthetic-private-reason",
            self.report(),
        )

    def test_read_only(self):
        self.put("recovery:security_blocked", 1)

        self.report()
        self.report()

        self.assertEqual(
            self.store.setting(
                "recovery:security_blocked"
            ),
            "1",
        )

    def test_no_api_requests(self):
        self.report()

        self.assertEqual(
            self.store.read(
                "SELECT COUNT(*) AS n FROM api_requests"
            )[0]["n"],
            0,
        )

    def test_no_events_created(self):
        before = self.store.read(
            "SELECT COUNT(*) AS n FROM events"
        )

        self.report()

        after = self.store.read(
            "SELECT COUNT(*) AS n FROM events"
        )

        self.assertEqual(before, after)

    def test_report_bounded(self):
        self.assertLessEqual(
            len(self.report()), 500
        )

    def test_menu_registered(self):
        self.assertIn(
            "safety",
            {item["command"] for item in menu()},
        )

    def test_help_documented(self):
        self.assertIn(
            "/safety",
            "\n".join(help_pages()),
        )

    def test_no_unlock_command(self):
        self.assertNotIn(
            "unlock",
            {item["command"] for item in menu()},
        )

    def test_no_false_readiness_claim(self):
        self.assertIn(
            "Vẫn cần xác minh API",
            self.report(),
        )


if __name__ == "__main__":
    unittest.main()
