import tempfile
import unittest

from types import SimpleNamespace

from ai_factory.store import Store
from ai_factory.telegram import Telegram
from ai_factory.telegram_budget import budget_report
from ai_factory.telegram_commands import menu, help_pages


class TelegramBudgetTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.store = Store(self.tmp.name)

        self.cfg = SimpleNamespace(
            owner_id=123,
            max_attempts=3,
            max_requests_per_day=10,
        )

        self.bot = Telegram.__new__(Telegram)
        self.bot.store = self.store
        self.bot.cfg = self.cfg

    def report(self):
        with self.store.tx() as c:
            return budget_report(
                self.store, c, self.cfg
            )

    def insert_request(
        self, status="ok", purpose="work",
        input_tokens=20, output_tokens=10,
        started=None
    ):
        with self.store.tx() as c:
            c.execute("""
                INSERT INTO api_requests(
                    purpose,started,status,
                    request_bytes,input_tokens,
                    output_tokens
                ) VALUES(?,?,?,?,?,?)
            """, (
                purpose,
                self.store.clock()
                if started is None else started,
                status, 100,
                input_tokens, output_tokens,
            ))

    def consume(self, sender=123, chat=123):
        self.bot._consume({
            "update_id": 1,
            "message": {
                "from": {"id": sender},
                "chat": {
                    "id": chat,
                    "type": "private",
                },
                "text": "/budget",
            },
        })

    def test_empty_budget(self):
        self.assertIn("0/10", self.report())
        self.assertIn("Còn lại: 10", self.report())

    def test_successful_usage(self):
        self.insert_request()
        report = self.report()
        self.assertIn("1/10", report)
        self.assertIn("Token đầu vào: 20", report)
        self.assertIn("Token đầu ra: 10", report)

    def test_ambiguous_request_charged(self):
        self.insert_request(
            status="ambiguous",
            input_tokens=None,
            output_tokens=None,
        )
        report = self.report()
        self.assertIn("1/10", report)
        self.assertIn(
            "Yêu cầu chưa rõ token: 1", report
        )

    def test_reserved_request_charged(self):
        self.insert_request(status="reserved")
        self.assertIn("Còn lại: 9", self.report())

    def test_probe_counted(self):
        self.insert_request(purpose="recovery_probe")
        self.assertIn(
            "Lượt kiểm tra phục hồi: 1",
            self.report(),
        )

    def test_previous_day_excluded(self):
        self.insert_request(
            started=self.store.clock() - 86400
        )
        self.assertIn("0/10", self.report())

    def test_warning_threshold(self):
        for _ in range(5):
            self.insert_request()

        self.assertIn(
            "Ngưỡng cảnh báo: 50%", self.report()
        )

    def test_budget_exhausted(self):
        for _ in range(10):
            self.insert_request()

        report = self.report()
        self.assertIn("Còn lại: 0", report)
        self.assertIn("100%", report)

    def test_no_balance_claim(self):
        self.assertIn(
            "không phải số dư thực tế",
            self.report(),
        )

    def test_invalid_config(self):
        self.cfg.max_requests_per_day = True
        self.assertIsNone(self.report())

    def test_menu_contains_intake_commands(self):
        names = {r["command"] for r in menu()}
        self.assertIn("use", names)
        self.assertIn("new", names)

    def test_help_format(self):
        pages = help_pages()
        self.assertEqual(len(pages), 3)

        for page in pages:
            self.assertLessEqual(len(page), 500)
            self.assertNotIn(r"\n", page)

    def test_owner_budget_command(self):
        self.consume()

        rows = self.store.read(
            "SELECT message FROM events "
            "WHERE kind='telegram_reply'"
        )

        self.assertEqual(len(rows), 1)
        self.assertIn("0/10", rows[0]["message"])

    def test_unauthorized_budget_command(self):
        self.consume(sender=999)

        self.assertEqual(
            self.store.read(
                "SELECT * FROM events "
                "WHERE kind='telegram_reply'"
            ),
            [],
        )

    def test_budget_command_no_api(self):
        self.consume()

        self.assertEqual(
            self.store.read(
                "SELECT * FROM api_requests"
            ),
            [],
        )

    def test_budget_command_no_task(self):
        self.consume()

        self.assertEqual(
            self.store.read("SELECT * FROM tasks"),
            [],
        )


if __name__ == "__main__":
    unittest.main()
