import tempfile
import unittest

from pathlib import Path

from ai_factory.store import Store
from ai_factory.workspace import inventory
from ai_factory.patch_control import PatchControl
from ai_factory.patch_history import PatchHistory


class PatchControlTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        root = Path(self.tmp.name)

        self.store = Store(str(root / "state"))

        project = self.store.project(
            "patch-control", "Offline fixture"
        )

        self.task = self.store.submit(
            project, "Repair", "Repair source", "work", 3
        )

        self.store.claim()

        self.digest = "a" * 64

        session = self.store.new_session(self.task)

        self.store.session_end(
            self.task,
            session,
            "verification_failed",
            self.digest,
            "verification_failed",
        )

        self.workspace = root / "workspace"
        self.parent = root / "candidates"

        self.workspace.mkdir(mode=0o700)
        self.parent.mkdir(mode=0o700)

        (self.workspace / "src").mkdir()
        (self.workspace / "tests").mkdir()

        (self.workspace / "src/value.py").write_text(
            "value = 1\n"
        )

        (self.workspace / "tests/test_value.py").write_text(
            "import unittest\n"
            "from value import value\n"
            "class ValueTests(unittest.TestCase):\n"
            "    def test_value(self):\n"
            "        self.assertEqual(value, 2)\n"
        )

        self.baseline = inventory(self.workspace)

        self.feedback = {
            "version": 1,
            "category": "assertion",
            "tests_run": 1,
            "expected_tests": 1,
            "failures": [
                {"kind": "FAIL", "category": "assertion"}
            ],
            "fingerprint": "a" * 64,
        }

        self.calls = 0

    def control(self, **overrides):
        options = {
            "task_id": self.task,
            "checkpoint": self.digest,
            "budget_available": lambda: True,
            "max_total": 4,
        }

        options.update(overrides)

        return PatchControl(self.store, **options)

    def execute(self, control, replacement="value = 2\n"):
        def propose(**kwargs):
            self.calls += 1

            return {
                "path": "src/value.py",
                "before_sha256": self.baseline["src/value.py"],
                "replacement": replacement,
            }

        return control.run(
            self.workspace,
            reason="verification_failed",
            feedback=self.feedback,
            allowed_paths={"src/value.py"},
            expected_inventory=self.baseline,
            expected_tests=1,
            candidate_parent=self.parent,
            propose=propose,
            max_attempts=1,
        )

    def test_running_task_allowed(self):
        self.assertTrue(self.control().may_continue())

    def test_budget_denied(self):
        control = self.control(
            budget_available=lambda: False
        )

        result = self.execute(control)

        self.assertEqual(result["reason"], "budget_unavailable")
        self.assertEqual(self.calls, 0)

    def test_verified_patch_registered(self):
        result = self.execute(self.control())

        self.assertEqual(result["status"], "verified")
        self.assertFalse(result["promoted"])

        self.assertEqual(
            PatchHistory(self.store).count(self.task), 1
        )

    def test_duplicate_across_worker_runs(self):
        self.execute(self.control(), "value = 3\n")

        result = self.execute(
            self.control(), "value = 3\n"
        )

        self.assertEqual(result["reason"], "duplicate_patch")

    def test_duplicate_after_database_reopen(self):
        self.execute(self.control(), "value = 3\n")

        self.store = Store(
            str(Path(self.tmp.name) / "state")
        )

        result = self.execute(
            self.control(), "value = 3\n"
        )

        self.assertEqual(result["reason"], "duplicate_patch")

    def test_total_limit_prevents_proposal(self):
        control = self.control(max_total=1)

        self.execute(control, "value = 3\n")

        result = self.execute(self.control(max_total=1))

        self.assertEqual(result["reason"], "budget_unavailable")
        self.assertEqual(self.calls, 1)

    def test_atomic_total_limit(self):
        control = self.control(max_total=1)

        self.assertTrue(control.register(
            "src/value.py", "b" * 64, "c" * 64
        ))

        with self.assertRaisesRegex(
            ValueError, "patch_total_limit"
        ):
            control.register(
                "src/value.py", "b" * 64, "d" * 64
            )

    def test_wrong_checkpoint_denied(self):
        control = self.control(checkpoint="e" * 64)

        self.assertFalse(control.may_continue())

        result = self.execute(control)

        self.assertEqual(result["status"], "stopped")
        self.assertEqual(self.calls, 0)

    def test_paused_system_denied(self):
        with self.store.tx() as conn:
            self.store.put(conn, "paused", 1)

        result = self.execute(self.control())

        self.assertEqual(result["status"], "stopped")
        self.assertEqual(self.calls, 0)

    def test_finished_task_denied(self):
        self.store.finish(
            self.task, "blocked", "offline_fixture"
        )

        result = self.execute(self.control())

        self.assertEqual(result["status"], "stopped")
        self.assertEqual(self.calls, 0)

    def test_cannot_override_control(self):
        with self.assertRaisesRegex(
            ValueError, "patch_control_override_denied"
        ):
            self.control().run(
                self.workspace,
                budget_available=lambda: True,
            )

    def test_original_and_api_ledger_preserved(self):
        ledger = self.store.read(
            "SELECT * FROM api_requests"
        )

        before = self.store.task(self.task)

        self.execute(self.control())

        self.assertEqual(
            inventory(self.workspace), self.baseline
        )

        self.assertEqual(
            ledger,
            self.store.read("SELECT * FROM api_requests")
        )

        after = self.store.task(self.task)

        for key in (
            "attempts", "allowance", "rotations",
            "stale", "last_hash",
        ):
            self.assertEqual(before[key], after[key])
