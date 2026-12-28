import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from ai_factory.acceptance import local_acceptance, until
from ai_factory.config import Config
from ai_factory.diagnostics import health
from ai_factory.store import Store
from ai_factory.supervisor import background, command, completion_result, environment, supervise


class SupervisorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='af-sup-')
        self.addCleanup(self.tmp.cleanup)

    def test_background_acceptance_report_with_launcher_exit_and_restart(self):
        root = Path(self.tmp.name) / 'evidence'
        report = local_acceptance(root)
        self.assertEqual(report['status'], 'PASS', report)
        self.assertTrue(report['simulation'])
        self.assertTrue(all(report['checks'].values()))
        self.assertEqual(json.loads((root / 'report.json').read_text()), report)
        with self.assertRaises(FileExistsError): local_acceptance(root)

    def test_zero_exit_without_independent_task_verification_is_unknown(self):
        store = Store(Path(self.tmp.name) / 'state')
        result = completion_result(store, 12345, 0)
        self.assertEqual(result['status'], 'UNKNOWN')
        self.assertFalse(result['independently_verified'])
        self.assertEqual(result['reason'], 'process_exit_without_independent_task_verification')

    def test_nonzero_exit_is_failed_and_run_identity_is_preserved(self):
        store = Store(Path(self.tmp.name) / 'state')
        with store.tx() as c:
            c.execute("""INSERT INTO controller_runs
                (id,pid,mode,once_only,started,status,last_heartbeat,ticks,last_outcome)
                VALUES('durable-run',12345,'mock',0,1,'stopped',2,3,'blocked')""")
        result = completion_result(store, 12345, 1)
        self.assertEqual(result['status'], 'FAILED')
        self.assertEqual(result['run_id'], 'durable-run')
        self.assertEqual(result['run_status'], 'stopped')
        self.assertEqual(result['last_outcome'], 'blocked')
        self.assertFalse(result['independently_verified'])

    def spawn(self, store, config):
        process = subprocess.Popen(command(store.root, config, supervisor=True),
            env=environment(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True)
        def cleanup():
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=15)
        self.addCleanup(cleanup)
        return process

    def test_launch_budget_survives_supervisor_restart_and_excludes_duplicate(self):
        store = Store(Path(self.tmp.name) / 'state')
        config = Path(self.tmp.name) / 'mock.toml'
        config.write_text('[controller]\ntick_seconds=3600\ncontroller_restart_seconds=1\nmax_controller_starts=2\n')
        process = self.spawn(store, config)
        first = until(lambda: store.read("SELECT * FROM controller_runs WHERE ticks>=1"))[0]
        duplicate = self.spawn(store, config)
        self.assertEqual(duplicate.wait(timeout=5), 1)
        self.assertEqual(store.read('SELECT starts FROM supervision'), [{'starts':1}])
        os.kill(first['pid'], signal.SIGKILL)
        second = until(lambda: store.read("SELECT * FROM controller_runs WHERE id<>? AND ticks>=1", (first['id'],)))[0]
        os.kill(second['pid'], signal.SIGKILL)
        self.assertEqual(process.wait(timeout=6), 0)
        self.assertEqual(store.read('SELECT status,starts FROM supervision'), [{'status':'exhausted','starts':2}])
        restarted = self.spawn(store, config)
        self.assertEqual(restarted.wait(timeout=5), 0)
        self.assertEqual(store.read('SELECT status,starts FROM supervision'), [{'status':'exhausted','starts':2}])
        self.assertEqual(len(store.read('SELECT * FROM controller_runs')), 2)
        self.assertIn('supervisor_exhausted', health(Config(), store)['issues'])

    def test_live_root_refused_before_any_child_or_provider(self):
        from unittest.mock import patch
        from ai_factory.supervisor import background, supervise
        store = Store(Path(self.tmp.name) / 'state')
        cfg = Config(mode='orimise', engine='codex', key_file='/not-read')
        with patch('ai_factory.supervisor.os.geteuid', return_value=0), \
             patch('ai_factory.supervisor.subprocess.Popen', side_effect=AssertionError('must not launch')):
            for operation in (background, supervise):
                with self.assertRaisesRegex(ValueError, 'live_requires_non_root'):
                    operation(cfg, store)
        self.assertFalse(store.read('SELECT * FROM supervision'))

    def test_supervisor_sigkill_stops_orphan_and_restart_preserves_budget(self):
        store = Store(Path(self.tmp.name) / 'state')
        config = Path(self.tmp.name) / 'mock.toml'
        config.write_text('[controller]\ntick_seconds=3600\nmax_controller_starts=2\n')
        process = self.spawn(store, config)
        first = until(lambda: store.read('SELECT * FROM controller_runs WHERE ticks>=1'))[0]
        process.kill()
        process.wait(timeout=5)
        # No reused PID signalling. The exclusive controller lock is the evidence
        # that its private lifeline observed supervisor death and released state.
        from ai_factory.controller import worker_lock
        def unlocked():
            try:
                with worker_lock(store.root): return True
            except BlockingIOError: return False
        until(unlocked)
        restarted = self.spawn(store, config)  # Explicit test restart, no service claimed.
        second = until(lambda: store.read('SELECT * FROM controller_runs WHERE id<>? AND ticks>=1',
                                          (first['id'],)))[0]
        self.assertNotEqual(first['pid'], second['pid'])
        self.assertEqual(store.read('SELECT starts FROM supervision'), [{'starts':2}])
        self.assertEqual(store.read('SELECT status FROM controller_runs WHERE id=?', (first['id'],)),
                         [{'status':'interrupted'}])
        restarted.terminate()
        self.assertEqual(restarted.wait(timeout=5), 0)

    def test_background_reports_exhausted_budget(self):
        from ai_factory.supervisor import background
        store = Store(Path(self.tmp.name) / 'state')
        config = Path(self.tmp.name) / 'mock.toml'
        config.write_text('[controller]\nmax_controller_starts=1\n')
        with store.tx() as c:
            c.execute("INSERT INTO supervision(id,pid,status,starts,updated) VALUES(1,0,'exhausted',1,0)")
        with self.assertRaisesRegex(ValueError, 'controller_start_limit'):
            background(Config.load(config), store, config)

    def live_config(self):
        # No real credential, provider or native execution in these unit tests.
        return Config(mode='orimise', engine='codex', key_file='/not-read',
                      controller_restart_seconds=1)

    def preflight_report(self, ready=True, telegram='SKIP'):
        return {'ready_for_bounded_live_probe':ready, 'checks':[
            {'name':'telegram_secret_permissions', 'status':telegram}]}

    def test_preflight_failure_preserves_budget_and_history_across_restarts(self):
        store = Store(Path(self.tmp.name) / 'state')
        with store.tx() as c:
            c.execute("INSERT INTO supervision(id,pid,status,starts,updated) VALUES(1,0,'stopped',1,0)")
            store.event(c, None, 'history_sentinel', 'preserve')
        with patch('ai_factory.supervisor.os.geteuid', return_value=995), \
             patch('ai_factory.supervisor.doctor', return_value=self.preflight_report(False)) as probe, \
             patch('ai_factory.supervisor.subprocess.Popen') as launch:
            for _ in range(2):
                self.assertFalse(supervise(self.live_config(), store))
            self.assertEqual(probe.call_count, 2)
            launch.assert_not_called()
        self.assertEqual(store.read('SELECT starts,status,reason FROM supervision'), [
            {'starts':1, 'status':'failed', 'reason':'controller_preflight_failed'}])
        self.assertEqual(len(store.read("SELECT * FROM events WHERE kind='history_sentinel'")), 1)
        self.assertFalse(store.read('SELECT * FROM controller_runs'))
        self.assertFalse(store.read('SELECT * FROM api_requests'))
        self.assertFalse(store.read("SELECT * FROM events WHERE kind='controller_launch_reserved'"))

    def test_preflight_rechecked_after_crash_before_next_reservation(self):
        store = Store(Path(self.tmp.name) / 'state')
        child = Mock(pid=123456, poll=Mock(return_value=1), wait=Mock(return_value=1))
        with patch('ai_factory.supervisor.os.geteuid', return_value=995), \
             patch('ai_factory.supervisor.doctor', side_effect=[
                 self.preflight_report(), self.preflight_report(False)]) as probe, \
             patch('ai_factory.supervisor.subprocess.Popen', return_value=child) as launch:
            self.assertFalse(supervise(self.live_config(), store))
            self.assertEqual(probe.call_count, 2)
            launch.assert_called_once()
        self.assertEqual(store.read('SELECT starts,reason FROM supervision'), [
            {'starts':1, 'reason':'controller_preflight_failed'}])
        self.assertEqual(len(store.read("SELECT * FROM events WHERE kind='controller_launch_reserved'")), 1)
        self.assertEqual(len(store.read("SELECT * FROM events WHERE kind='controller_restart'")), 1)

    def test_preflight_exceptions_and_unsafe_telegram_fail_closed(self):
        for failure in (OSError('private-value'), ValueError('private-value'), 'telegram'):
            with self.subTest(failure=type(failure).__name__):
                store = Store(Path(self.tmp.name) / str(type(failure).__name__))
                probe = {'return_value':self.preflight_report(telegram='FAIL')} if failure == 'telegram' else {
                    'side_effect':failure}
                with patch('ai_factory.supervisor.os.geteuid', return_value=995), \
                     patch('ai_factory.supervisor.doctor', **probe), \
                     patch('ai_factory.supervisor.subprocess.Popen') as launch:
                    self.assertFalse(supervise(self.live_config(), store))
                    launch.assert_not_called()
                self.assertEqual(store.read('SELECT starts,reason FROM supervision'), [
                    {'starts':0, 'reason':'controller_preflight_failed'}])
                self.assertNotIn('private-value', str(store.read('SELECT * FROM events')))

    def test_exhausted_budget_does_not_probe_or_launch(self):
        store = Store(Path(self.tmp.name) / 'state')
        cfg = self.live_config()
        with store.tx() as c:
            c.execute("INSERT INTO supervision(id,pid,status,starts,updated) VALUES(1,0,'exhausted',?,0)",
                      (cfg.max_controller_starts,))
        with patch('ai_factory.supervisor.os.geteuid', return_value=995), \
             patch('ai_factory.supervisor.doctor') as probe, \
             patch('ai_factory.supervisor.subprocess.Popen') as launch:
            self.assertTrue(supervise(cfg, store))
            probe.assert_not_called()
            launch.assert_not_called()
        self.assertEqual(store.read('SELECT starts FROM supervision'), [{'starts':cfg.max_controller_starts}])

    def test_stop_during_preflight_does_not_reserve_or_launch(self):
        store = Store(Path(self.tmp.name) / 'state')
        def probe(*args):
            signal.raise_signal(signal.SIGTERM)
            return self.preflight_report()
        with patch('ai_factory.supervisor.os.geteuid', return_value=995), \
             patch('ai_factory.supervisor.doctor', side_effect=probe), \
             patch('ai_factory.supervisor.subprocess.Popen') as launch:
            self.assertTrue(supervise(self.live_config(), store))
            launch.assert_not_called()
        self.assertEqual(store.read('SELECT starts,reason FROM supervision'), [
            {'starts':0, 'reason':'operator_stop'}])

    def test_live_background_waits_for_slow_preflight_but_remains_bounded(self):
        for ready in (True, False):
            with self.subTest(ready=ready):
                elapsed = [0]
                def sleep(seconds): elapsed[0] += 1
                def read(query, *args):
                    if ready and elapsed[0] >= 6:
                        return [{'status':'running', 'child_pid':54321, 'starts':1}]
                    return []
                store = Mock(root=Path(self.tmp.name), read=Mock(side_effect=read))
                child = Mock(pid=123456, poll=Mock(return_value=None))
                with patch('ai_factory.supervisor.os.geteuid', return_value=995), \
                     patch('ai_factory.supervisor.subprocess.Popen', return_value=child), \
                     patch('ai_factory.supervisor.time.monotonic', side_effect=lambda: elapsed[0]), \
                     patch('ai_factory.supervisor.time.sleep', side_effect=sleep):
                    if ready:
                        self.assertEqual(background(self.live_config(), store)['supervisor_pid'], child.pid)
                        self.assertEqual(elapsed[0], 6)
                        child.terminate.assert_not_called()
                    else:
                        with self.assertRaisesRegex(ValueError, '^background_start_timeout$'):
                            background(self.live_config(), store)
                        self.assertEqual(elapsed[0], 90)
                        child.terminate.assert_called_once()
                        child.wait.assert_called_once_with(timeout=15)

    def test_background_propagates_only_fixed_preflight_reason(self):
        for reason in ('controller_preflight_failed', 'private-value'):
            store = Mock(root=Path(self.tmp.name), read=Mock(return_value=[
                {'status':'failed', 'reason':reason}]))
            child = Mock(pid=123456, poll=Mock(return_value=1))
            with patch('ai_factory.supervisor.os.geteuid', return_value=995), \
                 patch('ai_factory.supervisor.subprocess.Popen', return_value=child):
                expected = reason if reason == 'controller_preflight_failed' else 'background_start_failed'
                with self.assertRaisesRegex(ValueError, '^'+expected+'$'):
                    background(self.live_config(), store)


if __name__ == '__main__':
    unittest.main()
