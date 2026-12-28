import unittest

from ai_factory.safe_notification import safe_notification


class SafeNotificationTests(unittest.TestCase):
    def render(self, kind="api_blocked", **extra):
        row = {
            "event_id": 12,
            "task_id": 5,
            "kind": kind,
            "message": "SENSITIVE_TEST_MARKER",
        }
        row.update(extra)
        return safe_notification(row)

    def test_event_id(self):
        self.assertIn("#12", self.render())

    def test_task_id(self):
        self.assertIn("#5", self.render())

    def test_api_blocked(self):
        self.assertIn("/api_check", self.render())

    def test_api_recovered(self):
        self.assertIn(
            "phục hồi",
            self.render("api_recovered"),
        )

    def test_budget(self):
        self.assertIn(
            "/budget",
            self.render("api_budget_warning"),
        )

    def test_raw_message_not_exported(self):
        self.assertNotIn(
            "SENSITIVE_TEST_MARKER",
            self.render(),
        )

    def test_unknown_kind_not_exported(self):
        self.assertNotIn(
            "SENSITIVE_TEST_MARKER",
            self.render("SENSITIVE_TEST_MARKER"),
        )

    def test_token_not_exported(self):
        self.assertNotIn(
            "123456:FAKE_TOKEN",
            self.render(message="123456:FAKE_TOKEN"),
        )

    def test_unknown_api_key_not_exported(self):
        self.assertNotIn(
            "FAKE_PROVIDER_KEY",
            self.render(message="FAKE_PROVIDER_KEY"),
        )

    def test_invalid_event(self):
        with self.assertRaises(ValueError):
            self.render(event_id="secret")

    def test_invalid_task(self):
        self.assertNotIn(
            "secret",
            self.render(task_id="secret"),
        )

    def test_unhashable_kind(self):
        self.assertTrue(self.render(["invalid"]))

    def test_large_message(self):
        self.assertLess(
            len(self.render(message="X" * 100000)),
            500,
        )

    def test_security_alert(self):
        self.assertIn(
            "bảo mật",
            self.render("security_violation"),
        )

    def test_task_failure(self):
        self.assertIn(
            "thất bại",
            self.render("failed"),
        )

    def test_no_task(self):
        self.assertNotIn(
            "Nhiệm vụ #",
            self.render(task_id=None),
        )


if __name__ == "__main__":
    unittest.main()
