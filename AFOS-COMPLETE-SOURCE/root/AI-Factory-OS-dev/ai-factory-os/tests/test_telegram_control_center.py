import tempfile
import unittest

from ai_factory.store import Store
from ai_factory.telegram_commands import (
    help_pages, menu, read_command, server_report
)

class TelegramControlCenterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(self.temp.name)

    def command(self, name, task_id=None):
        with self.store.tx() as c:
            return read_command(self.store,c,name,task_id)

    def test_help_aliases(self):
        for name in ("/", "/help", "/start"):
            self.assertEqual(self.command(name),help_pages())

    def test_help_fits_outbox_limit(self):
        for page in help_pages():
            self.assertLessEqual(len(page),500)

    def test_menu(self):
        rows = menu()
        names = {r["command"] for r in rows}
        self.assertIn("help",names)
        self.assertIn("stopall",names)
        self.assertNotIn("/",names)
        self.assertEqual(len(names),len(rows))

    def test_server(self):
        report = server_report()
        self.assertIn("RAM",report)
        self.assertIn("CPU",report)
        self.assertIn("Ổ đĩa",report)

    def test_status(self):
        self.assertIn("TRẠNG THÁI",self.command("/status")[0])

    def test_api(self):
        self.assertIn("Tổng yêu cầu",self.command("/api")[0])

    def test_missing_task(self):
        self.assertIn(
            "Không tìm thấy",self.command("/task",999)[0]
        )

    def test_task_usage(self):
        self.assertIn("/task ID",self.command("/task")[0])

    def test_empty_queries(self):
        for name in (
            "/projects","/tasks","/queue","/progress",
            "/history","/errors","/blocked"
        ):
            self.assertTrue(self.command(name))

    def test_unknown_command(self):
        self.assertIsNone(self.command("/unknown"))

    def test_control_not_executed_by_monitor(self):
        self.assertIsNone(self.command("/stopall"))

    def test_budget_does_not_invent_balance(self):
        self.assertIn(
            "Chưa xác minh",self.command("/budget")[0]
        )

if __name__ == "__main__":
    unittest.main()
