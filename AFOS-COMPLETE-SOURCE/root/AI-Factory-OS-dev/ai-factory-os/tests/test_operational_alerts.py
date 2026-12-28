import tempfile
import unittest

from ai_factory.store import Store
from ai_factory.operational_alerts import OperationalAlerts


class OperationalAlertsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)

        self.store = Store(tmp.name)
        self.resources = {
            "memory_mb": 4096,
            "disk_mb": 40960,
        }

        self.monitor = OperationalAlerts(
            self.store, 100,
            resources=lambda: self.resources,
        )

    def count(self, kind):
        return self.store.read(
            "SELECT COUNT(*) AS total FROM events WHERE kind=?",
            (kind,),
        )[0]["total"]

    def test_normal_resources(self):
        self.monitor.tick()
        self.assertEqual(self.count("low_memory"), 0)
        self.assertEqual(self.count("low_disk"), 0)

    def test_low_memory(self):
        self.resources["memory_mb"] = 100
        self.monitor.tick()
        self.assertEqual(self.count("low_memory"), 1)

    def test_low_disk(self):
        self.resources["disk_mb"] = 100
        self.monitor.tick()
        self.assertEqual(self.count("low_disk"), 1)

    def test_deduplicate(self):
        self.resources["memory_mb"] = 100
        self.monitor.tick()
        self.monitor.tick()
        self.assertEqual(self.count("low_memory"), 1)

    def test_recovered(self):
        self.resources["memory_mb"] = 100
        self.monitor.tick()
        self.resources["memory_mb"] = 4096
        self.monitor.tick()
        self.assertEqual(
            self.count("resource_recovered"), 1
        )

    def test_new_incident(self):
        self.resources["memory_mb"] = 100
        self.monitor.tick()
        self.resources["memory_mb"] = 4096
        self.monitor.tick()
        self.resources["memory_mb"] = 100
        self.monitor.tick()
        self.assertEqual(self.count("low_memory"), 2)

    def test_unknown_memory(self):
        self.resources["memory_mb"] = None
        self.monitor.tick()
        self.assertEqual(self.count("low_memory"), 0)

    def test_unknown_disk(self):
        self.resources["disk_mb"] = None
        self.monitor.tick()
        self.assertEqual(self.count("low_disk"), 0)

    def test_restart(self):
        self.resources["memory_mb"] = 100
        self.monitor.tick()

        monitor = OperationalAlerts(
            self.store, 100,
            resources=lambda: self.resources,
        )
        monitor.tick()

        self.assertEqual(self.count("low_memory"), 1)

    def test_persistent_outbox(self):
        self.resources["disk_mb"] = 100
        self.monitor.tick()
        self.assertEqual(
            len(self.store.read("SELECT * FROM outbox")),
            1,
        )

    def test_no_api(self):
        self.monitor.tick()
        self.assertEqual(
            self.store.read("SELECT * FROM api_requests"),
            [],
        )

    def test_budget_integration(self):
        with self.store.tx() as c:
            for _ in range(50):
                c.execute("""
                    INSERT INTO api_requests(
                        purpose,started,status,request_bytes
                    ) VALUES(?,?,?,?)
                """, (
                    "test", self.store.clock(), "ok", 10,
                ))

        self.monitor.tick()
        self.assertEqual(
            self.count("api_budget_warning"), 1
        )


if __name__ == "__main__":
    unittest.main()
