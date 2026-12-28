"""Independent notification loop without model access."""

import fcntl
import os
import stat
import time
from contextlib import contextmanager
from pathlib import Path

from .monitor import Monitor
from .operational_alerts import OperationalAlerts


@contextmanager
def telegram_lock(root):
    path = Path(root) / "telegram-service.lock"

    fd = os.open(
        path,
        os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
        0o600,
    )

    try:
        info = os.fstat(fd)

        if not stat.S_ISREG(info.st_mode):
            raise RuntimeError("invalid_lock")

        if info.st_uid != os.getuid():
            raise RuntimeError("invalid_lock_owner")

        if info.st_mode & 0o077:
            raise RuntimeError("invalid_lock_permissions")

        fcntl.flock(
            fd,
            fcntl.LOCK_EX | fcntl.LOCK_NB,
        )

        yield
    finally:
        os.close(fd)


class TelegramService:
    def __init__(
        self,
        store,
        notifier,
        daily_limit,
        *,
        interval=2,
        monitor_interval=30,
        clock=time.monotonic,
        sleeper=time.sleep,
    ):
        if type(interval) is not int or not 1 <= interval <= 60:
            raise ValueError("invalid_interval")

        if (
            type(monitor_interval) is not int
            or not 5 <= monitor_interval <= 300
        ):
            raise ValueError("invalid_monitor_interval")

        self.store = store
        self.notifier = notifier
        self.interval = interval
        self.monitor_interval = monitor_interval
        self.clock = clock
        self.sleeper = sleeper

        self.monitor = Monitor(store)
        self.alerts = OperationalAlerts(
            store, daily_limit
        )

        self.next_monitor = None
        self.stopping = False

    def stop(self):
        self.stopping = True

    def record(self, key, value):
        with self.store.tx() as c:
            self.store.put(
                c, "telegram_service:" + key, value
            )

    def component(self, name, operation):
        try:
            operation()
        except Exception:
            # Never persist exception text or credentials.
            self.record(name, "error")
            return False

        self.record(name, "ok")
        return True

    def tick(self):
        if self.stopping:
            return "stopped"

        self.record(
            "heartbeat",
            self.store.clock(),
        )

        now = self.clock()

        if (
            self.next_monitor is None
            or now >= self.next_monitor
        ):
            self.component(
                "monitor", self.monitor.tick
            )

            self.component(
                "alerts", self.alerts.tick
            )

            self.next_monitor = (
                now + self.monitor_interval
            )

        if self.stopping:
            return "stopped"

        self.component(
            "poll", self.notifier.poll
        )

        if self.stopping:
            return "stopped"

        self.component(
            "flush", self.notifier.flush
        )

        return "running"

    def run(self, root):
        if os.geteuid() == 0:
            raise RuntimeError("root_execution_denied")

        with telegram_lock(root):
            self.record("status", "running")

            try:
                self.component(
                    "menu",
                    self.notifier.register_commands,
                )

                while not self.stopping:
                    self.tick()

                    if not self.stopping:
                        self.sleeper(self.interval)

            finally:
                self.record("status", "stopped")
