import http.client
import json
import os
from pathlib import Path
import signal
import socket
import sys
import tempfile
import time
import unittest

from ai_factory.config import Config
from ai_factory.controller import Controller
from ai_factory.gateway import serve
from ai_factory.provider import MockAI, ProviderError
from ai_factory.runner import MockRunner, bounded_process
from ai_factory.store import Store
from ai_factory.workspace import Workspace


class ProcessMonitorRegressions(unittest.TestCase):
    def test_closed_output_does_not_shorten_process_deadline(self):
        code = "import os,time; print('done',flush=True); os.close(1); os.close(2); time.sleep(2.6)"
        rc, out, why = bounded_process([sys.executable, "-c", code],
                                     timeout=6, cancel=lambda: False)
        self.assertEqual((rc, out, why), (0, b"done\n", ""))

    def test_closed_output_keeps_timeout_cancel_and_interrupt_active(self):
        for expected in ("timeout", "operator_stop", "provider_error"):
            with self.subTest(reason=expected), tempfile.TemporaryDirectory(prefix="af-eof-") as tmp:
                marker = Path(tmp) / "closed"
                code = ("import os,time,pathlib,sys; os.close(1); os.close(2); "
                        "pathlib.Path(sys.argv[1]).touch(); time.sleep(60)")
                observed_at = None

                def stop_reason():
                    nonlocal observed_at
                    if marker.exists():
                        if observed_at is None:
                            observed_at = time.monotonic()
                        if time.monotonic() - observed_at >= 0.2:
                            return expected
                    return ""

                start = time.monotonic()
                rc, out, why = bounded_process(
                    [sys.executable, "-c", code, str(marker)],
                    timeout=0.8 if expected == "timeout" else 6,
                    cancel=(lambda: bool(stop_reason())) if expected == "operator_stop" else lambda: False,
                    interrupt=stop_reason if expected == "provider_error" else None)
                elapsed = time.monotonic() - start
                self.assertTrue(marker.exists(), "child must close output before the stop")
                self.assertEqual((out, why), (b"", expected))
                self.assertNotEqual(rc, 0)
                self.assertLess(elapsed, 4)
                if expected == "timeout":
                    self.assertGreaterEqual(elapsed, 0.8)


class AuditRegressions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="af-audit-")
        self.addCleanup(self.tmp.cleanup)
        self.now = 1000000
        self.store = Store(self.tmp.name, lambda: self.now)
        self.cfg = Config()
        self.project = self.store.project("audit", "Owner goal")
        self.work = Workspace(self.store.root)
        self.controller = Controller(self.cfg, self.store, MockAI(), MockRunner())

    def test_auth_gate_never_expires_without_operator(self):
        self.controller._api_error("auth")
        self.now += 2 * 365 * 86400
        task = self.store.submit(self.project, "work", "test", "work", 3)
        self.assertEqual(self.controller.tick(), "api_wait")
        self.assertIsNone(self.store.claim())
        with self.assertRaisesRegex(ValueError, "api_paused"):
            self.store.reserve(self.cfg, None, None, "planner", 100)
        self.assertEqual(self.store.task(task)["attempts"], 0)
        self.assertFalse(self.store.read("SELECT * FROM api_requests"))

    def test_discovery_respects_project_owner_intervention(self):
        task = self.store.submit(self.project, "paused", "original task", "work", 3)
        self.store.control("pause", task)
        self.assertFalse(self.controller.discover())
        other = self.store.project("other", "Other authorized goal")
        self.assertTrue(self.controller.discover())
        tasks = self.store.read("SELECT project_id FROM tasks ORDER BY id")
        self.assertEqual(tasks, [{"project_id": self.project}, {"project_id": other}])

    def test_worker_retrieves_only_own_project_memory(self):
        task = self.store.submit(self.project, "memory", "use evidence", "work", 3)
        other = self.store.project("other", "Other goal")
        other_task = self.store.submit(other, "other", "other", "work", 3)
        with self.store.tx() as c:
            for project, tid, summary in ((self.project, task, "verified prior result"),
                                           (other, other_task, "private other project")):
                c.execute("INSERT INTO memories(project_id,task_id,digest,summary,created) VALUES(?,?,?,?,?)",
                          (project, tid, "a" * 64, summary, self.now))
        project = self.store.read("SELECT * FROM projects WHERE id=?", (self.project,))[0]
        prompt = self.controller._prompt(self.store.task(task), project, self.work.path(self.project), "ok")
        self.assertIn("verified prior result", prompt)
        self.assertIn("untrusted_memory", prompt)
        self.assertNotIn("private other project", prompt)

    def test_prompt_keeps_full_objective_and_valid_json(self):
        task = self.store.submit(self.project, "large", "T" * 8192, "work", 3)
        project = {"goal": "G" * 8192}
        workspace = self.work.path(self.project)
        (workspace / "NEXT_TASK.md").write_text("auxiliary" * 1000)
        prompt = self.controller._prompt(self.store.task(task), project, workspace, "ok")
        context = json.loads(prompt.split("\n", 1)[1])
        self.assertEqual(context["task"], "T" * 8192)
        self.assertEqual(context["goal"], "G" * 8192)
        self.assertLess(len(prompt.encode()), 21000)

    def test_process_group_cleaned_after_leader_exits(self):
        marker = Path(self.tmp.name) / "descendant.pid"
        code = ("import subprocess,sys,pathlib; "
                "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'],"
                "stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL); "
                "pathlib.Path(sys.argv[1]).write_text(str(p.pid))")
        rc, _, why = bounded_process([sys.executable, "-c", code, str(marker)],
                                     timeout=3, cancel=lambda: False)
        pid = int(marker.read_text())
        try:
            self.assertEqual((rc, why), (0, ""))
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                status = Path(f"/proc/{pid}/stat")
                if not status.exists() or status.read_text().split()[2] == "Z":
                    break
                time.sleep(.02)
            else:
                self.fail("descendant survived bounded process cleanup")
        finally:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def test_gateway_clears_error_after_successful_request(self):
        class Provider:
            cfg = self.cfg
            store = self.store
            calls = 0
            def send(self, payload, *args, on_chunk=None):
                self.calls += 1
                if self.calls == 1:
                    raise ProviderError("rate_limit")
                on_chunk(None, "application/json", 200)
                on_chunk(b"{}", None, None)

        class Connection(http.client.HTTPConnection):
            def connect(conn):
                conn.sock = socket.socket(socket.AF_UNIX)
                conn.sock.connect(str(path))

        with serve(self.store.root, Provider(), 1, "test") as (directory, gateway):
            path = directory / "gateway.sock"
            for expected in (429, 200):
                conn = Connection("localhost")
                try:
                    conn.request("POST", "/v1/responses", body=b"{}")
                    response = conn.getresponse()
                    self.assertEqual(response.status, expected)
                    response.read()
                finally:
                    conn.close()
            self.assertEqual(gateway.failure, "")
