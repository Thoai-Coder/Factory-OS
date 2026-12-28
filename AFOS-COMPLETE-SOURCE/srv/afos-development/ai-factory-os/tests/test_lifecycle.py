from dataclasses import replace
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from ai_factory.config import Config
from ai_factory.controller import Controller
from ai_factory.diagnostics import doctor, health
from ai_factory.provider import MockAI
from ai_factory.runner import MockRunner
from ai_factory.store import Store


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="af-life-")
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.cfg = Config()
        self.env = {"HOME": self.tmp.name,
                    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                    "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
                    "PYTHONDONTWRITEBYTECODE": "1"}

    def child(self, argv):
        process = subprocess.Popen(argv, env=self.env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   start_new_session=True)
        def cleanup():
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=5)
        self.addCleanup(cleanup)
        return process

    def until(self, predicate, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(.02)
        self.fail("process evidence did not arrive before deadline")

    def test_sigterm_wakes_hour_long_tick(self):
        conf = Path(self.tmp.name) / "test.toml"
        conf.write_text("[controller]\ntick_seconds=3600\n")
        process = self.child([sys.executable, "-m", "ai_factory", "--state", self.tmp.name,
                              "--config", str(conf), "run"])
        self.until(lambda: self.store.read("SELECT 1 FROM controller_runs WHERE ticks>=1"))
        self.assertTrue(health(self.cfg, self.store)["healthy"])
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(timeout=4), 0)
        run = self.store.read("SELECT * FROM controller_runs")[0]
        self.assertEqual((run["status"], run["reason"]), ("stopped", "graceful_stop"))
        self.assertIsNotNone(run["ended"])
        self.assertEqual(health(self.cfg, self.store)["continuous_controller_24h"]["status"],
                         "INSUFFICIENT_DURATION")

    def test_sigkill_restart_preserves_task_and_request_history(self):
        project = self.store.project("recovery", "Test crash recovery locally")
        task = self.store.submit(project, "recovery", "preserve work and ledger", "work", 3)
        # Trusted fault fixture. No model, provider or system service is invoked.
        code = """
import sys, time
from ai_factory.config import Config
from ai_factory.controller import Controller
from ai_factory.provider import MockAI
from ai_factory.runner import MockRunner
from ai_factory.store import Store
store=Store(sys.argv[1])
cfg=Config(tick_seconds=1)
class Interrupted(MockRunner):
    def execute(self,task,session,workspace,prompt):
        (workspace/'preserved.txt').write_text('durable candidate progress')
        store.reserve(cfg,task['id'],session,'local_fault_fixture',10)
        (store.root/'worker_started').write_text(session)
        while True: time.sleep(.05)
Controller(cfg,store,MockAI(),Interrupted()).run()
"""
        process = self.child([sys.executable, "-c", code, self.tmp.name])
        marker = Path(self.tmp.name) / "worker_started"
        self.until(marker.exists)
        old_session = marker.read_text()
        old_run = self.store.read("SELECT id FROM controller_runs")[0]["id"]
        process.kill()
        process.wait(timeout=4)
        restarted = self.child([sys.executable, "-m", "ai_factory", "--state", self.tmp.name, "run", "--once"])
        self.assertEqual(restarted.wait(timeout=5), 0)
        current = self.store.task(task)
        self.assertEqual((current["id"], current["status"], current["attempts"]), (task, "succeeded", 2))
        sessions = self.store.read("SELECT * FROM sessions WHERE task_id=? ORDER BY attempt", (task,))
        self.assertEqual(len(sessions), 2)
        self.assertEqual((sessions[0]["id"], sessions[0]["reason"]), (old_session, "controller_crash"))
        self.assertNotEqual(sessions[0]["id"], sessions[1]["id"])
        self.assertEqual(self.store.read("SELECT status FROM api_requests"), [{"status": "ambiguous"}])
        self.assertEqual(self.store.read("SELECT status FROM controller_runs WHERE id=?", (old_run,)),
                         [{"status": "interrupted"}])
        self.assertEqual((Path(self.tmp.name) / "projects" / str(project) / "preserved.txt").read_text(),
                         "durable candidate progress")
        with self.assertRaisesRegex(ValueError, "task_not_running"):
            self.store.reserve(replace(self.cfg, max_requests_per_task=1), task, None, "test", 10)

    def test_heartbeat_gap_and_mock_never_imply_live_acceptance(self):
        now = [1000.0]
        store = Store(Path(self.tmp.name) / "clock", lambda: now[0])
        run_id = store.start_run("mock")
        with store.tx() as c:
            c.execute("UPDATE controller_runs SET elapsed_seconds=86400,ticks=2 WHERE id=?", (run_id,))
        report = health(self.cfg, store)
        self.assertEqual(report["continuous_controller_24h"]["status"], "PASS")
        self.assertTrue(report["continuous_controller_24h"]["simulation"])
        self.assertEqual(report["production_acceptance"], "NOT_RUN")
        with store.tx() as c:
            c.execute("UPDATE controller_runs SET max_heartbeat_gap_seconds=61 WHERE id=?", (run_id,))
        self.assertEqual(health(self.cfg, store)["continuous_controller_24h"]["status"], "FAIL")
        now[0] += 61
        self.assertFalse(health(self.cfg, store)["healthy"])

    def test_once_is_never_continuous_acceptance(self):
        controller = Controller(self.cfg, self.store, MockAI(), MockRunner())
        controller.run(once=True)
        report = health(self.cfg, self.store)
        self.assertEqual(report["run"]["ticks"], 1)
        self.assertEqual(report["run"]["status"], "stopped")
        self.assertEqual(report["continuous_controller_24h"]["status"], "FAIL")

    def test_error_run_is_recorded_without_raw_exception(self):
        controller = Controller(self.cfg, self.store, MockAI(), MockRunner())
        with patch.object(controller, "tick", side_effect=ValueError("untrusted secret-like body")):
            with self.assertRaises(ValueError):
                controller.run(once=True)
        run = self.store.read("SELECT * FROM controller_runs")[0]
        self.assertEqual((run["status"], run["reason"]), ("failed", "controller_error"))
        self.assertNotIn("secret-like", json.dumps(self.store.read("SELECT * FROM events")))

    def test_doctor_never_contacts_live_services(self):
        with patch("ai_factory.provider.Orimise.send", side_effect=AssertionError("network forbidden")), \
             patch("ai_factory.telegram.Telegram._request", side_effect=AssertionError("Telegram forbidden")):
            report = doctor(self.cfg, self.store)
        self.assertEqual(report["network_requests"], 0)
        self.assertEqual(report["live_acceptance"], "NOT_RUN")
        self.assertFalse(report["ready_for_bounded_live_probe"])
        self.assertTrue(any(row["name"] == "bubblewrap" for row in report["checks"]))


if __name__ == "__main__":
    unittest.main()
