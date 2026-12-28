import tempfile
import unittest

from ai_factory.store import Store
from ai_factory.budget_monitor import BudgetMonitor


class BudgetMonitorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)

        self.now = 1800000000
        self.store = Store(tmp.name, lambda: self.now)
        self.monitor = BudgetMonitor(self.store, 100)

    def add(self, count, status="ok"):
        with self.store.tx() as c:
            for _ in range(count):
                c.execute("""
                    INSERT INTO api_requests(
                        purpose,started,status,request_bytes,
                        input_tokens,output_tokens
                    ) VALUES(?,?,?,?,?,?)
                """, (
                    "test", self.now, status,
                    10, 20, 5,
                ))

    def test_below_threshold(self):
        self.add(49)
        self.assertIsNone(self.monitor.tick())

    def test_threshold_50(self):
        self.add(50)
        self.assertEqual(self.monitor.tick(), 50)

    def test_threshold_75(self):
        self.add(75)
        self.assertEqual(self.monitor.tick(), 75)

    def test_threshold_90(self):
        self.add(90)
        self.assertEqual(self.monitor.tick(), 90)

    def test_threshold_100(self):
        self.add(100)
        self.assertEqual(self.monitor.tick(), 100)

    def test_deduplication(self):
        self.add(50)
        self.monitor.tick()
        self.assertIsNone(self.monitor.tick())

    def test_restart_deduplication(self):
        self.add(75)
        self.monitor.tick()
        monitor = BudgetMonitor(self.store, 100)
        self.assertIsNone(monitor.tick())

    def test_new_threshold(self):
        self.add(50)
        self.monitor.tick()
        self.add(25)
        self.assertEqual(self.monitor.tick(), 75)

    def test_new_day(self):
        self.add(50)
        self.monitor.tick()
        self.now += 86400
        self.assertIsNone(self.monitor.tick())
        self.add(50)
        self.assertEqual(self.monitor.tick(), 50)

    def test_ambiguous_requests_counted(self):
        self.add(50, "ambiguous")
        self.assertEqual(self.monitor.tick(), 50)

    def test_reserved_requests_counted(self):
        self.add(50, "reserved")
        self.assertEqual(self.monitor.tick(), 50)

    def test_known_tokens(self):
        self.add(2)
        data = self.monitor.snapshot()
        self.assertEqual(data["known_input_tokens"], 40)
        self.assertEqual(data["known_output_tokens"], 10)

    def test_persistent_outbox(self):
        self.add(50)
        self.monitor.tick()
        self.assertEqual(
            len(self.store.read("SELECT * FROM outbox")),
            1,
        )

    def test_no_api_generated(self):
        self.monitor.tick()
        self.assertEqual(
            self.store.read("SELECT * FROM api_requests"),
            [],
        )

    def test_invalid_budget(self):
        with self.assertRaises(ValueError):
            BudgetMonitor(self.store, 0)


if __name__ == "__main__":
    unittest.main()
