"""Bounded process-resource checks for worker execution.

The monitor is deliberately fail-closed when a process cannot be inspected.
It does not change cgroups, namespaces, or host-wide limits.
"""

from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import time


@dataclass(frozen=True)
class RuntimeQuota:
    """Limits applied to one worker process group."""

    max_wall_seconds: int = 3600
    max_cpu_seconds: int = 3600
    max_memory_bytes: int = 2 * 1024 * 1024 * 1024
    max_processes: int = 64
    min_free_bytes: int = 512 * 1024 * 1024

    def __post_init__(self):
        for name in (
            "max_wall_seconds",
            "max_cpu_seconds",
            "max_memory_bytes",
            "max_processes",
            "min_free_bytes",
        ):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError("invalid_" + name)


@dataclass(frozen=True)
class ProcessSample:
    cpu_seconds: float
    memory_bytes: int
    process_count: int


@dataclass(frozen=True)
class QuotaDecision:
    allowed: bool
    reason: str
    sample: ProcessSample | None = None
    free_bytes: int | None = None


def _read_process_sample(pid, *, proc_root=Path("/proc"), clock_ticks=None):
    """Read scalar process metrics without retaining process output."""
    if type(pid) is not int or pid <= 0:
        raise ValueError("invalid_pid")
    root = Path(proc_root) / str(pid)
    if clock_ticks is None:
        clock_ticks = os.sysconf("SC_CLK_TCK")
    if type(clock_ticks) is not int or clock_ticks < 1:
        raise ValueError("invalid_clock_ticks")

    stat_fields = (root / "stat").read_text(encoding="ascii").split()
    if len(stat_fields) < 17:
        raise ValueError("invalid_process_stat")
    # Fields 14 and 15 are user and system CPU time. The command name can
    # contain spaces, so locate the closing parenthesis before splitting.
    stat_text = (root / "stat").read_text(encoding="ascii")
    closing = stat_text.rfind(")")
    if closing < 0:
        raise ValueError("invalid_process_stat")
    tail = stat_text[closing + 2 :].split()
    if len(tail) < 13:
        raise ValueError("invalid_process_stat")
    user = int(tail[11])
    system = int(tail[12])

    memory = 0
    for line in (root / "status").read_text(encoding="ascii").splitlines():
        if line.startswith("VmRSS:"):
            memory = int(line.split()[1]) * 1024
            break

    process_count = sum(1 for item in (root / "task").iterdir() if item.name.isdigit())
    return ProcessSample(
        cpu_seconds=(user + system) / clock_ticks,
        memory_bytes=memory,
        process_count=process_count,
    )


class QuotaMonitor:
    """Evaluate a worker against immutable runtime limits."""

    def __init__(self, quota, *, sampler=_read_process_sample, disk_usage=shutil.disk_usage,
                 monotonic=time.monotonic):
        if not isinstance(quota, RuntimeQuota):
            raise ValueError("invalid_runtime_quota")
        self.quota = quota
        self.sampler = sampler
        self.disk_usage = disk_usage
        self.monotonic = monotonic

    def check(self, pid, started, *, workspace, now=None):
        if type(started) not in (int, float) or started < 0:
            raise ValueError("invalid_start_time")
        current = self.monotonic() if now is None else now
        elapsed = current - started
        if elapsed < 0:
            return QuotaDecision(False, "clock_reversed")
        if elapsed >= self.quota.max_wall_seconds:
            return QuotaDecision(False, "wall_time")
        try:
            sample = self.sampler(pid)
        except (OSError, ValueError, UnicodeError):
            return QuotaDecision(False, "process_uninspectable")
        if sample.cpu_seconds >= self.quota.max_cpu_seconds:
            return QuotaDecision(False, "cpu_time", sample)
        if sample.memory_bytes >= self.quota.max_memory_bytes:
            return QuotaDecision(False, "memory", sample)
        if sample.process_count >= self.quota.max_processes:
            return QuotaDecision(False, "processes", sample)
        try:
            free = self.disk_usage(workspace).free
        except (OSError, ValueError):
            return QuotaDecision(False, "disk_uninspectable", sample)
        if free < self.quota.min_free_bytes:
            return QuotaDecision(False, "disk_free", sample, free)
        return QuotaDecision(True, "within_limits", sample, free)
