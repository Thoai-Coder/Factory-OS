"""Detached local supervision; fixed controller command, durable launch budget.

Not a system service or a substitute for host reboot/SSH acceptance.
"""
import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time

from .config import Config
from .controller import worker_lock
from .diagnostics import doctor
from .store import Store


@contextmanager
def supervision_lock(root):
    fd = os.open(root / 'supervisor.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def command(state, config=None, *, supervisor=False):
    argv = [sys.executable, '-m', 'ai_factory.supervisor' if supervisor else 'ai_factory',
            '--state', str(Path(state).resolve())]
    if config: argv += ['--config', str(Path(config).resolve())]
    return argv if supervisor else argv + ['run']


def environment():
    # Never inherit API keys or arbitrary configuration.
    env = {'PATH': '/usr/bin:/bin', 'PYTHONDONTWRITEBYTECODE': '1',
           'PYTHONPATH': str(Path(__file__).resolve().parents[1]),
           'HOME': str(Path.home()), 'LANG': 'C.UTF-8'}

    # Preserve only the systemd credential directory locator.
    # The provider still validates credential ownership and permissions.
    credential_dir = os.environ.get("CREDENTIALS_DIRECTORY")

    if credential_dir:
        path = Path(credential_dir)
        try:
            if path.is_absolute() and path.is_dir():
                env["CREDENTIALS_DIRECTORY"] = str(path)
        except OSError:
            pass

    return env


def completion_result(store, child_pid, returncode):
    """Describe process termination without treating it as task completion.

    The supervisor can verify that a controller run was durably recorded, but
    it cannot infer that the task objective passed its independent verifier.
    Keep that distinction explicit for reports and downstream notification.
    """
    runs = store.read(
        "SELECT id,status,ticks,last_outcome FROM controller_runs WHERE pid=? "
        "ORDER BY started DESC,rowid DESC LIMIT 1",
        (child_pid,),
    )
    run = runs[0] if runs else None
    exited_cleanly = returncode == 0
    result = {
        "status": "UNKNOWN" if exited_cleanly else "FAILED",
        "exit_code": int(returncode),
        "run_id": run["id"] if run else None,
        "run_recorded": run is not None,
        "run_status": run["status"] if run else None,
        "ticks": run["ticks"] if run else 0,
        "last_outcome": run["last_outcome"] if run else "",
        "independently_verified": False,
        "reason": "process_exit_without_independent_task_verification",
    }
    return result


def supervise(cfg, store, config=None):
    if cfg.mode != 'mock' and os.geteuid() == 0:
        raise ValueError('live_requires_non_root')
    stopping = threading.Event()
    def stop(sig, frame): stopping.set()
    with supervision_lock(store.root):
        # Never attach to or recover state belonging to an active direct runner.
        with worker_lock(store.root):
            pass
        with store.tx() as c:
            c.execute("""INSERT INTO supervision(id,pid,status,updated) VALUES(1,?,'starting',?)
                ON CONFLICT(id) DO UPDATE SET pid=excluded.pid,status='starting',
                child_pid=NULL,updated=excluded.updated,reason=''""", (os.getpid(), store.clock()))
        previous = {sig:signal.signal(sig, stop) for sig in (signal.SIGTERM, signal.SIGINT)}
        child = None
        writer = None
        status, reason = 'failed', 'supervisor_error'
        try:
            while not stopping.is_set():
                with store.tx() as c:
                    starts = c.execute('SELECT starts FROM supervision WHERE id=1').fetchone()[0]
                    if not cfg.autonomous_mode and starts >= cfg.max_controller_starts:
                        status, reason = 'exhausted', 'controller_start_limit'
                        break
                if cfg.mode != 'mock':
                    try:
                        report = doctor(cfg, store)
                        ready = report['ready_for_bounded_live_probe'] and all(
                            check['status'] in ('PASS', 'SKIP') for check in report['checks']
                            if check['name'] == 'telegram_secret_permissions')
                    except (OSError, ValueError):
                        ready = False
                    if not ready:
                        status, reason = 'failed', 'controller_preflight_failed'
                        break
                # The probe may take up to 40 seconds. A stop during it must
                # not reserve or launch another controller.
                if stopping.is_set():
                    status, reason = 'stopped', 'operator_stop'
                    break
                with store.tx() as c:
                    # Reserve before launch: a supervisor crash cannot refund a start.
                    c.execute("UPDATE supervision SET starts=starts+1,status='starting',updated=? WHERE id=1",
                              (store.clock(),))
                    store.event(c, None, 'controller_launch_reserved', str(starts+1))
                # A private pipe is a lifeline, not a PID-based kill capability.
                # Only this supervisor owns the writer. Its abrupt death closes
                # the pipe even when the launcher/SSH session is already gone.
                reader, writer = os.pipe()
                env = environment()
                env['AF_SUPERVISOR_FD'] = str(reader)
                try:
                    child = subprocess.Popen(command(store.root, config), env=env,
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        start_new_session=True, pass_fds=(reader,))
                except BaseException:
                    os.close(writer)
                    writer = None
                    raise
                finally:
                    os.close(reader)
                with store.tx() as c:
                    c.execute("UPDATE supervision SET status='running',child_pid=?,updated=? WHERE id=1",
                              (child.pid, store.clock()))
                while child.poll() is None and not stopping.wait(.1):
                    pass
                if stopping.is_set():
                    child.send_signal(signal.SIGTERM) if child.poll() is None else None
                    try: child.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(child.pid, signal.SIGKILL)
                        child.wait(timeout=5)
                    status, reason = 'stopped', 'operator_stop'
                    break
                rc = child.wait()
                result = completion_result(store, child.pid, rc)
                with store.tx() as c:
                    store.event(c, None, "supervisor_completion", json.dumps(
                        result, sort_keys=True, separators=(",", ":")),
                        result["status"] == "FAILED")
                os.close(writer)
                writer = None
                child = None
                if rc == 0:
                    if not cfg.autonomous_mode:
                        status, reason = 'stopped', 'controller_exit_unverified'
                        break
                    with store.tx() as c:
                        store.event(
                            c, None,
                            "controller_restart",
                            "unverified_exit"
                        )
                    stopping.wait(
                        cfg.temporary_retry_wait_seconds
                    )
                    continue
                with store.tx() as c:
                    c.execute("UPDATE supervision SET status='backoff',child_pid=NULL,updated=?,reason='controller_failed' WHERE id=1",
                              (store.clock(),))
                    store.event(c, None, 'controller_restart', 'nonzero_exit')
                stopping.wait(
                    cfg.temporary_retry_wait_seconds
                    if cfg.autonomous_mode
                    else cfg.controller_restart_seconds
                )
            else:
                status, reason = 'stopped', 'operator_stop'
        finally:
            if child is not None and child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait(timeout=5)
            if writer is not None:
                os.close(writer)
            with store.tx() as c:
                c.execute('UPDATE supervision SET status=?,reason=?,child_pid=NULL,updated=? WHERE id=1',
                          (status, reason, store.clock()))
                store.event(c, None, 'supervisor_stopped', reason, status in ('failed','exhausted'))
            for sig, handler in previous.items(): signal.signal(sig, handler)
        return status != 'failed'


def background(cfg, store, config=None):
    if cfg.mode != 'mock' and os.geteuid() == 0:
        raise ValueError('live_requires_non_root')
    # Child owns lock for its full lifetime. Concurrent starts fail closed.
    child = subprocess.Popen(command(store.root, config, supervisor=True), env=environment(),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True)
    # Live startup includes local doctor (40s) and child preflight (30s).
    deadline = time.monotonic() + (90 if cfg.mode != 'mock' else 5)
    while time.monotonic() < deadline:
        rows = store.read('SELECT * FROM supervision WHERE id=1 AND pid=?', (child.pid,))
        # A first task may take longer than launch readiness. Registration is
        # after preflight and exclusive lock; do not kill legitimate work while
        # waiting for its entire first tick to finish.
        ready = rows and rows[0]['status'] == 'running' and store.read(
            "SELECT 1 FROM controller_runs WHERE pid=? AND status='running'",
            (rows[0]['child_pid'],))
        if ready:
            return {'supervisor_pid':child.pid, 'state':str(store.root),
                    'starts':rows[0]['starts'], 'simulation':cfg.mode == 'mock'}
        if child.poll() is not None:
            if rows and rows[0]['reason'] in ('controller_start_limit', 'controller_preflight_failed'):
                raise ValueError(rows[0]['reason'])
            raise ValueError('background_start_failed')
        time.sleep(.02)
    # Do not leave an unacknowledged startup process behind.
    child.terminate()
    try: child.wait(timeout=15)
    except subprocess.TimeoutExpired:
        os.killpg(child.pid, signal.SIGKILL)
        child.wait(timeout=5)
    raise ValueError('background_start_timeout')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--state', required=True, type=Path)
    parser.add_argument('--config', type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if supervise(Config.load(args.config), Store(args.state), args.config) is False:
            return 1
    except (OSError, ValueError):
        return 1  # Never emit raw exceptions/config paths or provider logs.
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
