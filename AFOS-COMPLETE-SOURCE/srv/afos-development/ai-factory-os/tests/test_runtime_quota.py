import tempfile
import unittest
from pathlib import Path

from ai_factory.runtime_quota import (
    ProcessSample,
    QuotaMonitor,
    RuntimeQuota,
    _read_process_sample,
)


class RuntimeQuotaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="af-quota-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.quota = RuntimeQuota(
            max_wall_seconds=10,
            max_cpu_seconds=10,
            max_memory_bytes=1000,
            max_processes=10,
            min_free_bytes=100,
        )

    def monitor(self, sample, free=1000):
        return QuotaMonitor(
            self.quota,
            sampler=lambda pid: sample,
            disk_usage=lambda path: type("Usage", (), {"free": free})(),
            monotonic=lambda: 5,
        )

    def test_within_limits(self):
        decision = self.monitor(ProcessSample(1, 10, 2)).check(
            1, 0, workspace=self.root
        )
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.reason, "within_limits")

    def test_wall_time_checked_before_process_read(self):
        monitor = QuotaMonitor(
            self.quota, sampler=lambda pid: self.fail("sampler called"),
            disk_usage=lambda path: None, monotonic=lambda: 10,
        )
        decision = monitor.check(1, 0, workspace=self.root)
        self.assertEqual(decision.reason, "wall_time")

    def test_resource_limits_fail_closed(self):
        for sample, reason in (
            (ProcessSample(10, 1, 1), "cpu_time"),
            (ProcessSample(1, 1000, 1), "memory"),
            (ProcessSample(1, 1, 10), "processes"),
        ):
            with self.subTest(reason=reason):
                self.assertEqual(
                    self.monitor(sample).check(1, 0, workspace=self.root).reason,
                    reason,
                )

    def test_disk_limit(self):
        decision = self.monitor(ProcessSample(1, 1, 1), free=99).check(
            1, 0, workspace=self.root
        )
        self.assertEqual(decision.reason, "disk_free")
        self.assertEqual(decision.free_bytes, 99)

    def test_uninspectable_process_is_blocked(self):
        monitor = QuotaMonitor(
            self.quota, sampler=lambda pid: (_ for _ in ()).throw(OSError()),
            disk_usage=lambda path: None,
        )
        self.assertEqual(
            monitor.check(1, 0, workspace=self.root, now=5).reason,
            "process_uninspectable",
        )

    def test_invalid_quota_rejected(self):
        with self.assertRaisesRegex(ValueError, "invalid_max_processes"):
            RuntimeQuota(max_processes=0)

    def test_proc_sample_from_fixture(self):
        proc = self.root / "123"
        (proc / "task" / "123").mkdir(parents=True)
        (proc / "task" / "124").mkdir()
        (proc / "stat").write_text("123 (worker process) S 0 0 0 0 0 0 0 0 0 0 20 30 0 0 0 0 0 0 0")
        (proc / "status").write_text("Name:\tworker\nVmRSS:\t2 kB\n")
        sample = _read_process_sample(123, proc_root=self.root, clock_ticks=10)
        self.assertEqual(sample.cpu_seconds, 5)
        self.assertEqual(sample.memory_bytes, 2048)
        self.assertEqual(sample.process_count, 2)


if __name__ == "__main__":
    unittest.main()
