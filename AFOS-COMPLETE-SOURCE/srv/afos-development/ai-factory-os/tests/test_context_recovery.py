"""Real local subprocess/Unix HTTP; provider and Codex output are simulated."""
import http.client
import json
import os
from pathlib import Path
import select
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest

from ai_factory.config import Config
from ai_factory.acceptance import until
from ai_factory.controller import Controller
from ai_factory.gateway import serve
from ai_factory.provider import MockAI, Orimise, ProviderError
from ai_factory.runner import CodexRunner, MockRunner
from ai_factory.store import Store


# Fixed trusted fixture only. Never executes candidate/model-generated commands.
WORKER = r'''
import http.client, json, pathlib, socket, sys, time
path, workspace, mode, task, session = sys.argv[1:]
root = pathlib.Path(workspace)
if mode != 'stale':
    (root / 'NEXT_TASK.md').write_text('Task '+task+'; checkpoint '+session+'; next: continue same objective')
class Connection(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.connect(path)
conn = Connection('localhost', timeout=3)
payload = {'model':'gpt-6.1-sol', 'input': 'x'*190000 if mode == 'near' else mode}
conn.request('POST', '/v1/responses', body=json.dumps(payload).encode())
response = conn.getresponse()
status = response.status
response.read()
conn.close()
if status != 200:
    time.sleep(30)  # A stuck CLI must be terminated by the controller boundary.
    (root / 'must-not-reach').write_text('rotation failed')
else:
    print(json.dumps({'type':'item.completed','item':{'type':'agent_message',
          'text':json.dumps({'action':'done','summary':'offline fixture'})}}), flush=True)
'''


class LocalProvider:
    """No sockets to external services, credentials or paid APIs."""
    def __init__(self, cfg, store):
        self.cfg, self.store = cfg, store

    def send(self, body, task, session, purpose, on_chunk):
        wire = Orimise._validate(self, body)
        request = self.store.reserve(self.cfg, task, session, purpose, len(wire))
        failed = body['input'] in ('context', 'stale')
        self.store.complete_request(request, 'provider_context' if failed else 'ok')
        if failed:
            raise ProviderError('provider_context')
        on_chunk(None, 'application/json', 200)
        on_chunk(b'{}', None, None)


class FixtureRunner:
    def __init__(self, cfg, store, modes):
        self.cfg, self.store, self.modes = cfg, store, iter(modes)
        self.provider = LocalProvider(cfg, store)
        self.prompts = []
        self.workers = 0

    def execute(self, task, session, workspace, prompt):
        self.prompts.append(json.loads(prompt.split('\n', 1)[1]))
        mode = next(self.modes)
        self.workers += 1
        if mode == 'done':
            MockRunner().execute(task, session, workspace, prompt)
        with serve(self.store.root, self.provider, task['id'], session) as (directory, gateway):
            return CodexRunner._run(self, [sys.executable, '-I', '-B', '-c', WORKER,
                str(directory / 'gateway.sock'), str(workspace), mode, str(task['id']), session],
                task, gateway, workspace)

    def verify(self, task, workspace):
        return MockRunner().verify(task, workspace)


class ContextRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='af-ctx-')
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.cfg = Config(session_seconds=20)
        self.project = self.store.project('context', 'Preserve owner goal')
        self.task = self.store.submit(self.project, 'same task', 'Continue durable work', 'work', 3)

    def assert_simulated_rotation(self):
        task = self.store.task(self.task)
        self.assertEqual((task['status'], task['attempts'], task['rotations']), ('succeeded', 1, 3))
        sessions = self.store.read('SELECT * FROM sessions ORDER BY rowid')
        self.assertEqual([s['reason'] for s in sessions], ['context_rotate', 'provider_context', 'simulation'])
        self.assertEqual(len({s['id'] for s in sessions}), 3)
        self.assertTrue(all(s['ended'] is not None and s['attempt'] == 1 for s in sessions))
        completions = self.store.read('SELECT session_id,status FROM task_completions ORDER BY id')
        self.assertEqual(completions, [
            {'session_id': s['id'], 'status': status}
            for s, status in zip(sessions, ('INTERRUPTED', 'INTERRUPTED', 'MOCK'))
        ])
        self.assertEqual(self.store.read('SELECT * FROM verification_receipts'), [])
        return sessions

    def test_offline_rotation_persists_sessions_without_a_gateway(self):
        from ai_factory.runner import Result

        class RotateTwice(MockRunner):
            reasons = iter(('context_rotate', 'provider_context'))

            def execute(runner, task, session, workspace, prompt):
                reason = next(runner.reasons, None)
                if reason:
                    (workspace / 'NEXT_TASK.md').write_text('Continue ' + session)
                    return Result(reason)
                return super().execute(task, session, workspace, prompt)

        Controller(self.cfg, self.store, MockAI(), RotateTwice()).run(once=True)
        self.store = Store(self.tmp.name)
        self.assert_simulated_rotation()

    def test_near_limit_then_provider_error_continue_without_manual_restart(self):
        runner = FixtureRunner(self.cfg, self.store, ['near', 'context', 'done'])
        started = time.monotonic()
        Controller(self.cfg, self.store, MockAI(), runner).run(once=True)
        self.assertLess(time.monotonic() - started, 8)  # Not three session timeouts.
        sessions = self.assert_simulated_rotation()
        self.assertEqual({s['task_id'] for s in sessions}, {self.task})
        requests = self.store.read('SELECT session_id,status FROM api_requests ORDER BY id')
        self.assertEqual(requests, [{'session_id':sessions[1]['id'], 'status':'provider_context'},
                                    {'session_id':sessions[2]['id'], 'status':'ok'}])
        self.assertEqual(len(self.store.read('SELECT * FROM checkpoints')), 3)
        for prompt in runner.prompts[1:]:
            self.assertEqual(prompt['task_id'], self.task)
            self.assertEqual(prompt['goal'], 'Preserve owner goal')
            self.assertEqual(prompt['task'], 'Continue durable work')
            self.assertIn('Task '+str(self.task), prompt['untrusted_handoff'])
            self.assertNotIn('files', prompt)
        workspace = Path(self.tmp.name) / 'projects' / str(self.project)
        self.assertFalse((workspace / 'must-not-reach').exists())

    def test_repeated_context_failure_stops_at_no_progress_cap(self):
        runner = FixtureRunner(self.cfg, self.store, ['stale', 'stale'])
        Controller(self.cfg, self.store, MockAI(), runner).run(once=True)
        task = self.store.task(self.task)
        self.assertEqual((task['status'], task['reason'], task['attempts']), ('blocked', 'stagnant', 1))
        self.assertEqual(runner.workers, 2)
        self.assertEqual(len(self.store.read('SELECT * FROM api_requests')), 2)

    def test_request_cap_survives_fresh_contexts(self):
        from dataclasses import replace
        cfg = replace(self.cfg, max_requests_per_task=1)
        runner = FixtureRunner(cfg, self.store, ['context', 'done'])
        # Provider reservation failures are normalized just as in the real adapter.
        original = runner.provider.send
        def send(*args, **kwargs):
            try: return original(*args, **kwargs)
            except ValueError as exc: raise ProviderError(str(exc)) from None
        runner.provider.send = send
        Controller(cfg, self.store, MockAI(), runner).run(once=True)
        task = self.store.task(self.task)
        self.assertEqual((task['status'], task['reason']), ('blocked', 'task_request_limit'))
        self.assertEqual(len(self.store.read('SELECT * FROM api_requests')), 1)

    def test_context_boundary_is_sticky_and_denies_retry_in_same_session(self):
        provider = LocalProvider(self.cfg, self.store)
        claimed = self.store.claim()
        session = self.store.new_session(claimed['id'])
        class Connection(http.client.HTTPConnection):
            def connect(conn):
                conn.sock = socket.socket(socket.AF_UNIX)
                conn.sock.connect(str(path))
        with serve(self.store.root, provider, self.task, session) as (directory, gateway):
            path = directory / 'gateway.sock'
            for mode, expected in [('context', 400), ('done', 413)]:
                conn = Connection('localhost', timeout=3)
                try:
                    conn.request('POST', '/v1/responses', body=json.dumps({'model':self.cfg.model, 'input':mode}))
                    response = conn.getresponse()
                    self.assertEqual(response.status, expected)
                    response.read()
                finally:
                    conn.close()
            self.assertEqual(gateway.rotation_reason, 'provider_context')
        self.assertEqual(len(self.store.read('SELECT * FROM api_requests')), 1)

    def test_detached_launcher_rotates_context_and_finishes_same_task(self):
        from ai_factory.supervisor import environment
        env = environment()
        env['PYTHONPATH'] += os.pathsep + str(Path(__file__).resolve().parent)
        # Parent launcher exits before the worker begins any context transition.
        worker = """
import os, pathlib, sys, time
from ai_factory.config import Config
from ai_factory.controller import Controller
from ai_factory.provider import MockAI
from ai_factory.store import Store
from test_context_recovery import FixtureRunner
root = pathlib.Path(sys.argv[1])
while not (root / 'launcher-exited').exists(): time.sleep(.02)
store = Store(root)
cfg = Config(session_seconds=20)
Controller(cfg, store, MockAI(), FixtureRunner(cfg, store, ['near','context','done'])).run(once=True)
(root / 'detached-finished').write_text(str(os.getpid()))
"""
        launcher = """
import subprocess, sys
p = subprocess.Popen([sys.executable,'-c',sys.argv[1],sys.argv[2]],start_new_session=True,
                     stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
print(p.pid, flush=True)
"""
        launch = subprocess.run([sys.executable, '-c', launcher, worker, self.tmp.name],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5, check=True)
        pid = int(launch.stdout)
        try:
            self.assertEqual(os.getsid(pid), pid)
            (Path(self.tmp.name) / 'launcher-exited').write_text('launcher already returned')
            until(lambda: (Path(self.tmp.name) / 'detached-finished').exists())
            self.assert_simulated_rotation()
            self.assertEqual(len(self.store.read('SELECT * FROM checkpoints')), 3)
            self.assertEqual(self.store.read('SELECT status FROM api_requests ORDER BY id'),
                             [{'status':'provider_context'}, {'status':'ok'}])
        finally:
            try: os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError: pass

    def test_usage_and_missing_usage_rotate_before_next_upstream_request(self):
        from dataclasses import replace
        cfg = replace(self.cfg, max_requests_per_session=1)
        self.store.claim()
        for usage in ({'input_tokens':16000, 'output_tokens':20}, {}):
            session = self.store.new_session(self.task)
            request = self.store.reserve(cfg, self.task, session, 'usage_fixture', 20)
            self.store.complete_request(request, 'ok', usage)
            provider = LocalProvider(cfg, self.store)
            with serve(self.store.root, provider, self.task, session) as (directory, gateway):
                class Connection(http.client.HTTPConnection):
                    def connect(conn):
                        conn.sock = socket.socket(socket.AF_UNIX)
                        conn.sock.connect(str(directory / 'gateway.sock'))
                conn = Connection('localhost', timeout=3)
                try:
                    conn.request('POST', '/v1/responses', body=json.dumps({'model':cfg.model, 'input':'done'}))
                    response = conn.getresponse()
                    self.assertEqual(response.status, 413)
                    response.read()
                finally: conn.close()
                self.assertEqual(gateway.rotation_reason, 'context_rotate')
            self.assertEqual(len(self.store.read('SELECT * FROM api_requests WHERE session_id=?', (session,))), 1)
            # Gateway shutdown does not close the controller's durable session.
            with self.assertRaisesRegex(ValueError, 'session_already_active'):
                self.store.new_session(self.task)
            self.store.session_end(self.task, session, gateway.rotation_reason, '', '')
        # Independent of the request-count fallback, full provider usage triggers rotation.
        self.assertTrue(self.store.session_boundary(self.cfg,
            self.store.read('SELECT session_id FROM api_requests ORDER BY id LIMIT 1')[0]['session_id']))
        fresh = self.store.new_session(self.task)
        self.assertFalse(self.store.session_boundary(cfg, fresh))
        self.assertEqual(len(self.store.read('SELECT * FROM api_requests')), 2)
        self.store.session_end(self.task, fresh, 'fixture_done', '', '')
        self.assertEqual(self.store.read('SELECT id FROM sessions WHERE ended IS NULL'), [])

    def test_timeout_is_retry_and_never_context_rotation(self):
        from ai_factory.runner import Result
        class TimeoutRunner:
            calls = 0
            def execute(runner, *args):
                runner.calls += 1
                return Result('timeout')
        runner = TimeoutRunner()
        Controller(self.cfg, self.store, MockAI(), runner).run(once=True)
        task = self.store.task(self.task)
        self.assertEqual((task['status'], task['reason'], task['attempts'], task['rotations']),
                         ('queued', 'timeout', 1, 1))
        self.assertEqual(runner.calls, 1)

    def test_revisited_candidates_and_retry_cannot_reset_progress_caps(self):
        self.store.claim()
        for digest in ('a','b','a','b'):
            session = self.store.new_session(self.task)
            task = self.store.session_end(self.task, session, 'context_rotate', digest, '')
        self.assertEqual((task['stale'], task['rotations']), (2, 4))
        self.store.finish(self.task, 'queued', 'upstream')
        claimed = self.store.claim()
        self.assertEqual((claimed['stale'], claimed['rotations'], claimed['started']),
                         (2, 4, task['started']))
        class MustNotRun:
            def execute(runner, *args): raise AssertionError('stagnant task must not launch')
        Controller(self.cfg, self.store, MockAI(), MustNotRun()).execute(claimed)
        self.assertEqual(self.store.task(self.task)['reason'], 'stagnant')

    def test_supervisor_runs_context_rotations_after_its_launcher_exits(self):
        from ai_factory.supervisor import environment
        env = environment()
        env['PYTHONPATH'] += os.pathsep + str(Path(__file__).resolve().parent)
        # Only the test replaces the fixed controller command with a trusted
        # fixture. Production exposes no arbitrary-command launch interface.
        worker = """
import pathlib, sys, time
sys.path.insert(0,sys.argv[2])
from ai_factory.config import Config
from ai_factory.controller import Controller
from ai_factory.provider import MockAI
from ai_factory.store import Store
from test_context_recovery import FixtureRunner
root=pathlib.Path(sys.argv[1])
while not (root/'launcher-exited').exists(): time.sleep(.02)
store=Store(root); cfg=Config(tick_seconds=3600,session_seconds=20)
Controller(cfg,store,MockAI(),FixtureRunner(cfg,store,['near','context','done'])).run()
"""
        supervisor = """
import pathlib, sys
from unittest.mock import patch
from ai_factory.config import Config
from ai_factory.store import Store
from ai_factory.supervisor import supervise
with patch('ai_factory.supervisor.command',return_value=[sys.executable,'-c',sys.argv[1],sys.argv[2],sys.argv[3]]):
 supervise(Config(),Store(sys.argv[2]))
"""
        launcher = """
import subprocess, sys
p=subprocess.Popen([sys.executable,'-c',sys.argv[1],sys.argv[2],sys.argv[3],sys.argv[4]],
 start_new_session=True,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
print(p.pid,flush=True)
"""
        launch = subprocess.run([sys.executable,'-c',launcher,supervisor,worker,self.tmp.name,str(Path(__file__).resolve().parent)],
            env=env,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=5,check=True)
        pid = int(launch.stdout)
        supervisor_fd = os.pidfd_open(pid)
        try:
            self.assertEqual(os.getsid(pid), pid)
            (Path(self.tmp.name)/'launcher-exited').write_text('launcher returned')
            until(lambda: self.store.task(self.task)['status'] not in ('queued', 'running'))
            self.assert_simulated_rotation()
            self.assertEqual(self.store.read('SELECT starts FROM supervision'), [{'starts':1}])
            self.assertEqual(len(self.store.read('SELECT * FROM checkpoints')),3)
        finally:
            # Even on assertion failure, let the detached supervisor reap its
            # controller and finish SQLite writes before TemporaryDirectory cleanup.
            try:
                try: signal.pidfd_send_signal(supervisor_fd, signal.SIGTERM)
                except ProcessLookupError: pass
                self.assertTrue(select.select([supervisor_fd], [], [], 20)[0])
            finally:
                os.close(supervisor_fd)
        self.assertTrue(self.store.read("SELECT 1 FROM supervision WHERE status='stopped'"))


if __name__ == '__main__':
    unittest.main()
