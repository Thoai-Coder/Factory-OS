import tempfile
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ai_factory.store import Store
from ai_factory.workspace import Workspace, inventory
from ai_factory.patch_coordinator import PatchCoordinator
from ai_factory.provider import ProviderError


class PatchCoordinatorTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.store = Store(self.tmp.name)
        self.manager = Workspace(self.store.root)

        self.project = self.store.project(
            "Patch coordinator",
            "Offline repair fixture",
        )

        self.task = self.store.submit(
            self.project,
            "Repair",
            "Repair source",
            "work",
            3,
        )

        self.store.claim()

        self.workspace = self.manager.path(self.project)

        (self.workspace / "src").mkdir()
        (self.workspace / "tests").mkdir()

        self.source = self.workspace / "src/value.py"
        self.source.write_text("value = 1\n")

        (self.workspace / "tests/test_value.py").write_text(
            "import unittest\n"
            "from value import value\n"
            "class ValueTests(unittest.TestCase):\n"
            "    def test_value(self):\n"
            "        self.assertEqual(value, 2)\n"
        )

        self.baseline = inventory(self.workspace)
        self.checkpoint = self.manager.checkpoint(
            self.project
        )

        self.feedback = {
            "version": 1,
            "category": "assertion",
            "tests_run": 1,
            "expected_tests": 1,
            "failures": [
                {
                    "kind": "FAIL",
                    "category": "assertion",
                }
            ],
            "fingerprint": "a" * 64,
        }

        previous = self.store.new_session(self.task)

        self.store.session_end(
            self.task,
            previous,
            "verification_failed",
            self.checkpoint,
            "verification_failed",
            feedback=self.feedback,
        )

        self.session = self.store.new_session(
            self.task
        )

        self.coordinator = PatchCoordinator(
            self.store,
            SimpleNamespace(),
            self.manager,
        )

        self.calls = 0

    def execute(self, **overrides):
        options = {
            "task_id": self.task,
            "project_id": self.project,
            "session_id": self.session,
            "checkpoint": self.checkpoint,
            "allowed_paths": {"src/value.py"},
            "expected_tests": 1,
            "objective": "Repair value",
            "source_export_authorized": True,
        }

        options.update(overrides)

        return self.coordinator.run(**options)

    def adapter(self, replacement="value = 2\n"):
        def propose(**kwargs):
            self.calls += 1

            return {
                "path": "src/value.py",
                "before_sha256": self.baseline[
                    "src/value.py"
                ],
                "replacement": replacement,
            }

        return patch(
            "ai_factory.patch_coordinator.PatchProvider",
            return_value=SimpleNamespace(
                can_propose=lambda: True,
                propose=propose,
            ),
        )

    def test_verified_candidate(self):
        with self.adapter():
            result = self.execute()

        self.assertEqual(result["status"], "verified")
        self.assertFalse(result["promoted"])
        self.assertEqual(self.calls, 1)

        candidate = Path(result["candidate"])

        self.assertEqual(
            (candidate / "src/value.py").read_text(),
            "value = 2\n",
        )

        self.assertEqual(
            inventory(self.workspace),
            self.baseline,
        )

    def test_export_denied(self):
        with self.adapter():
            result = self.execute(
                source_export_authorized=False
            )

        self.assertEqual(
            result["reason"], "source_export_denied"
        )
        self.assertEqual(self.calls, 0)

    def test_wrong_checkpoint(self):
        with self.adapter():
            result = self.execute(
                checkpoint="b" * 64
            )

        self.assertEqual(
            result["status"], "deferred"
        )
        self.assertEqual(self.calls, 0)

    def test_wrong_project(self):
        with self.adapter():
            result = self.execute(
                project_id=self.project + 100
            )

        self.assertEqual(
            result["status"], "deferred"
        )
        self.assertEqual(self.calls, 0)

    def test_closed_session(self):
        with self.adapter():
            result = self.execute(
                session_id="nonexistent"
            )

        self.assertEqual(
            result["reason"], "patch_session_closed"
        )
        self.assertEqual(self.calls, 0)

    def test_protected_test_denied(self):
        with self.adapter():
            result = self.execute(
                allowed_paths={"tests/test_value.py"}
            )

        self.assertEqual(
            result["reason"], "patch_scope_denied"
        )
        self.assertEqual(self.calls, 0)

    def test_changed_workspace(self):
        self.source.write_text("value = 99\n")

        with self.adapter():
            result = self.execute()

        self.assertEqual(
            result["reason"],
            "patch_checkpoint_changed",
        )
        self.assertEqual(self.calls, 0)

    def test_wrong_expected_tests(self):
        with self.adapter():
            result = self.execute(expected_tests=2)

        self.assertEqual(
            result["reason"],
            "patch_test_count_changed",
        )
        self.assertEqual(self.calls, 0)

    def test_provider_failure_deferred(self):
        def fail(**kwargs):
            raise ProviderError("upstream")

        with patch(
            "ai_factory.patch_coordinator.PatchProvider",
            return_value=SimpleNamespace(
                can_propose=lambda: True,
                propose=fail,
            ),
        ):
            result = self.execute()

        self.assertEqual(
            result["reason"], "patch_provider_error"
        )

        self.assertEqual(
            inventory(self.workspace), self.baseline
        )

    def test_invalid_candidate_not_promoted(self):
        with self.adapter("value = 3\n"):
            result = self.execute()

        self.assertNotEqual(
            result["status"], "verified"
        )
        self.assertFalse(result["promoted"])

        self.assertEqual(
            inventory(self.workspace), self.baseline
        )
