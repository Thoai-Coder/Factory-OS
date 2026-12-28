import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from types import SimpleNamespace

from ai_factory.controller import Controller
from ai_factory.store import Store


class ControllerRecoveryHookTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.store = Store(Path(self.tmp.name))

        self.controller = SimpleNamespace(
            store=self.store,
            stopping=False,
            heartbeat=Mock(),
            maintenance=Mock(return_value=True),
            repair=Mock(),
            discover=Mock(return_value=False),
            execute=Mock(),
        )

        self.recovery = Mock()
        self.recovery.tick.return_value = "not_due"

        with self.store.tx() as c:
            self.store.put(c, "api_reason", "quota")
            self.store.put(
                c, "api_until",
                self.store.clock()+86400,
            )

    def tick(self):
        return Controller.tick(self.controller)

    def attach(self):
        self.controller._recovery_coordinator = (
            self.recovery
        )

    def test_disabled_by_default(self):
        self.assertEqual(self.tick(), "api_wait")
        self.recovery.tick.assert_not_called()

    def test_recovery_hook_called(self):
        self.attach()
        self.assertEqual(self.tick(), "api_wait")
        self.recovery.tick.assert_called_once_with()

    def test_recovered_result(self):
        self.attach()
        self.recovery.tick.return_value = "recovered"
        self.assertEqual(
            self.tick(), "api_recovered"
        )

    def test_failed_probe_keeps_waiting(self):
        self.attach()
        self.recovery.tick.return_value = "quota"
        self.assertEqual(self.tick(), "api_wait")

    def test_policy_denied_keeps_waiting(self):
        self.attach()
        self.recovery.tick.return_value = (
            "policy_denied"
        )
        self.assertEqual(self.tick(), "api_wait")

    def test_ambiguous_keeps_waiting(self):
        self.attach()
        self.recovery.tick.return_value = (
            "ambiguous"
        )
        self.assertEqual(self.tick(), "api_wait")

    def test_operator_pause(self):
        self.attach()

        with self.store.tx() as c:
            self.store.put(c, "paused", 1)

        self.assertEqual(self.tick(), "paused")
        self.recovery.tick.assert_not_called()

    def test_controller_stopping(self):
        self.attach()
        self.controller.stopping = True
        self.assertEqual(self.tick(), "api_wait")
        self.recovery.tick.assert_not_called()

    def test_disk_wait(self):
        self.attach()
        self.controller.maintenance.return_value = (
            False
        )
        self.assertEqual(self.tick(), "disk_wait")
        self.recovery.tick.assert_not_called()

    def test_no_discovery_during_recovery(self):
        self.attach()
        self.tick()
        self.controller.discover.assert_not_called()

    def test_no_execution_during_recovery(self):
        self.attach()
        self.tick()
        self.controller.execute.assert_not_called()
        self.controller.repair.assert_not_called()

    def test_no_execution_same_tick_as_recovery(self):
        self.attach()
        self.recovery.tick.return_value = "recovered"
        self.tick()
        self.controller.execute.assert_not_called()
        self.controller.discover.assert_not_called()

    def test_heartbeat_preserved(self):
        self.attach()
        self.tick()
        self.controller.heartbeat.assert_called_once()

    def test_recovery_runs_outside_transaction(self):
        self.attach()

        def recover():
            with self.store.tx() as c:
                self.store.put(
                    c, "test_recovery_hook", "1"
                )
            return "not_due"

        self.recovery.tick.side_effect = recover

        self.assertEqual(self.tick(), "api_wait")
        self.assertEqual(
            self.store.setting("test_recovery_hook"),
            "1",
        )

    def test_no_api_requests_without_transport(self):
        self.attach()
        self.tick()
        self.assertEqual(
            self.store.read(
                "SELECT * FROM api_requests"
            ),
            [],
        )

    def test_no_task_creation(self):
        self.attach()
        self.tick()
        self.assertEqual(
            self.store.read("SELECT * FROM tasks"),
            [],
        )


if __name__ == "__main__":
    unittest.main()
