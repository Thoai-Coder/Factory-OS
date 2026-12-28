import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from ai_factory.store import Store
from ai_factory.monitor import Monitor, VN


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.now = datetime(
            2026, 12, 26, 8, 0, tzinfo=VN
        ).timestamp()

        self.store = Store(Path(self.temp.name))
        self.store.clock = lambda: self.now
        self.monitor = Monitor(self.store)

    def events(self, kind):
        return self.store.read(
            "SELECT * FROM events WHERE kind=?",
            (kind,),
        )

    def heartbeat(self, offset=0):
        with self.store.tx() as c:
            c.execute(
                "INSERT INTO controller_runs("
                "id,pid,mode,once_only,started,"
                "status,last_heartbeat) "
                "VALUES('test',100,'mock',0,?,"
                "'running',?) "
                "ON CONFLICT(id) DO UPDATE SET "
                "last_heartbeat=excluded.last_heartbeat",
                (self.now, self.now-offset),
            )

    def test_summary_deduplicated(self):
        self.monitor.tick()
        self.monitor.tick()
        self.assertEqual(
            len(self.events("monitor_summary")), 1
        )

    def test_evening_summary(self):
        self.monitor.tick()
        self.now += 12 * 3600
        self.monitor.tick()
        self.assertEqual(
            len(self.events("monitor_summary")), 2
        )

    def test_no_summary_outside_schedule(self):
        self.now += 3600
        self.monitor.tick()
        self.assertEqual(
            self.events("monitor_summary"), []
        )

    def test_heartbeat_loss_and_recovery(self):
        self.heartbeat()
        self.monitor.tick()

        self.now += 121
        self.monitor.tick()
        self.monitor.tick()

        self.assertEqual(
            len(self.events("monitor_controller")), 1
        )

        self.heartbeat()
        self.monitor.tick()

        self.assertEqual(
            len(self.events("monitor_controller")), 2
        )

    def test_auth_block_preserved(self):
        with self.store.tx() as c:
            self.store.put(c, "api_reason", "auth")
            self.store.put(c, "api_until", 0)

        self.monitor.tick()
        self.monitor.tick()

        self.assertEqual(
            len(self.events("monitor_api")), 1
        )
        self.assertEqual(
            self.store.setting("api_reason"), "auth"
        )

        with self.store.tx() as c:
            self.assertTrue(
                self.store.api_blocked(c, self.now)
            )

    def test_api_gate_open_notification(self):
        with self.store.tx() as c:
            self.store.put(c, "api_reason", "quota")

        self.monitor.tick()

        with self.store.tx() as c:
            self.store.put(c, "api_reason", "")
            self.store.put(c, "api_until", 0)

        self.monitor.tick()

        self.assertEqual(
            len(self.events("monitor_api")), 2
        )

    def test_restart_deduplication(self):
        self.monitor.tick()
        Monitor(self.store).tick()

        self.assertEqual(
            len(self.events("monitor_summary")), 1
        )

    def test_pause_preserved(self):
        with self.store.tx() as c:
            self.store.put(c, "paused", 1)

        self.monitor.tick()

        self.assertEqual(
            self.store.setting("paused"), "1"
        )

    def test_no_ai_requests(self):
        self.monitor.tick()

        self.assertEqual(
            self.store.read(
                "SELECT count(*) AS n FROM api_requests"
            )[0]["n"],
            0,
        )

    def test_durable_outbox(self):
        self.monitor.tick()

        self.assertEqual(
            self.store.read(
                "SELECT count(*) AS n FROM outbox"
            )[0]["n"],
            1,
        )

    def test_progress_interval(self):
        with self.store.tx() as c:
            c.execute(
                "INSERT INTO projects(id,name,goal) "
                "VALUES(1,'test','test')"
            )

            c.execute(
                "INSERT INTO tasks("
                "id,project_id,title,objective,kind,"
                "fingerprint,status,allowance,"
                "created,available,attempts) "
                "VALUES(1,1,'test','test','work',"
                "'test','running',4,?,?,1)",
                (self.now,self.now),
            )

        self.monitor.tick()
        self.now += 299
        self.monitor.tick()

        self.assertEqual(
            len(self.events("monitor_progress")), 1
        )

        self.now += 1
        self.monitor.tick()

        self.assertEqual(
            len(self.events("monitor_progress")), 2
        )
