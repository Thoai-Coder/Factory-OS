"""Bounded offline process acceptance. Always uses newly created mock state."""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

from .config import Config
from .diagnostics import health
from .store import Store
from .supervisor import environment
from .workspace import Workspace


def until(predicate, seconds=8):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        result = predicate()
        if result: return result
        time.sleep(.02)
    raise ValueError('evidence_timeout')


def local_acceptance(directory):
    directory = Path(directory).resolve()
    directory.mkdir(mode=0o700, parents=False, exist_ok=False)
    store = Store(directory / 'state')
    config = directory / 'mock.toml'
    config.write_text('[controller]\ntick_seconds=3600\ncontroller_restart_seconds=1\nmax_controller_starts=2\n')
    cfg = Config.load(config)
    report = {'scope':'offline_local_process', 'simulation':True, 'paid_api_calls':0,
              'telegram_calls':0, 'checks':{}, 'status':'FAIL',
              'not_run':['native_codex_context_compaction','live_provider','real_ssh_disconnect',
                         'systemd','reboot','24h_soak','production']}
    pid = None
    started = time.monotonic()
    try:
        project = store.project('offline-acceptance', 'Verify isolated mock continuity')
        task = store.submit(project, 'launcher independence', 'Run trusted offline fixture', 'work', 3)
        argv = [sys.executable, '-m', 'ai_factory', '--state', str(store.root),
                '--config', str(config), 'background']
        launch = subprocess.run(argv, env=environment(), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10, check=True)
        pid = json.loads(launch.stdout)['supervisor_pid']
        first = until(lambda: store.read("SELECT * FROM controller_runs WHERE ticks>=1"))[0]
        report['checks']['launcher_exited_controller_alive'] = (
            launch.returncode == 0 and store.task(task)['status'] == 'succeeded'
            and os.getsid(first['pid']) == first['pid'] and os.getsid(pid) == pid)
        # Trusted synthetic in-flight metadata while the mock controller sleeps.
        # No external request or model execution is represented by this reservation.
        recovery = store.submit(project, 'crash recovery', 'Preserve task and request history', 'work', 3)
        store.claim()
        session = store.new_session(recovery)
        request = store.reserve(cfg, recovery, session, 'synthetic_fault_fixture', 10)
        workspace = Workspace(store.root).path(project)
        (workspace / 'preserved.txt').write_text('offline durable progress')
        os.kill(first['pid'], signal.SIGKILL)
        second = until(lambda: store.read(
            "SELECT * FROM controller_runs WHERE id<>? AND ticks>=1", (first['id'],)))[0]
        recovered = store.task(recovery)
        report['checks']['automatic_restart_after_sigkill'] = first['id'] != second['id']
        report['checks']['durable_task_and_candidate'] = (
            recovered['status'] == 'succeeded' and recovered['attempts'] == 2
            and (workspace / 'preserved.txt').read_text() == 'offline durable progress')
        report['checks']['ambiguous_request_remains_charged'] = store.read(
            'SELECT status FROM api_requests WHERE id=?', (request,)) == [{'status':'ambiguous'}]
        report['checks']['crashed_session_preserved'] = store.read(
            'SELECT reason FROM sessions WHERE id=?', (session,)) == [{'reason':'controller_crash'}]
        report['run_ids'] = [first['id'], second['id']]
        report['task_ids'] = [task, recovery]
        report['session_ids'] = [s['id'] for s in store.read('SELECT id FROM sessions ORDER BY started')]
        report['request_fixture'] = 'synthetic_metadata_no_api_call'
        os.kill(pid, signal.SIGTERM)
        stopped = until(lambda: store.read("SELECT * FROM supervision WHERE status='stopped'"))[0]
        report['checks']['graceful_supervisor_stop'] = stopped['starts'] == 2
        report['health_after_stop'] = health(cfg, store)
        report['status'] = 'PASS' if all(report['checks'].values()) else 'FAIL'
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        report['error'] = type(exc).__name__  # Metadata only, no raw output.
    finally:
        if pid is None:
            rows = store.read('SELECT pid FROM supervision')
            if rows: pid = rows[0]['pid']
        if pid is not None:
            try: os.kill(pid, signal.SIGTERM)
            except ProcessLookupError: pass
            try: until(lambda: store.read("SELECT 1 FROM supervision WHERE status IN ('stopped','exhausted','failed')"))
            except ValueError: report['cleanup'] = 'FAILED'
        report['elapsed_seconds'] = round(time.monotonic() - started, 3)
        temporary = directory / 'report.tmp'
        temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        temporary.replace(directory / 'report.json')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', required=True, type=Path,
                        help='New directory only; never reuses live state')
    args = parser.parse_args()
    os.umask(0o077)
    try:
        report = local_acceptance(args.directory)
    except (OSError, ValueError):
        print(json.dumps({'status':'FAIL', 'error':'new_directory_required'}))
        return 1
    print(json.dumps({'status':report['status'], 'simulation':True,
                      'report':str(args.directory / 'report.json')}))
    return 0 if report['status'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
