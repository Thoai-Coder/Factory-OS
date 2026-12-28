"""Offline tests for operator-authorized candidate verification."""

import io
import json
import tempfile
import unittest

from contextlib import redirect_stdout
from types import SimpleNamespace

from ai_factory.cli import main as cli_main
from ai_factory.config import Config
from ai_factory.controller import Controller
from ai_factory.runner import Result
from ai_factory.store import Store
from ai_factory.workspace import Workspace


class VerifiedCandidateRecoveryTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.store = Store(self.tmp.name)
        self.work = Workspace(self.store.root)
        self.cfg = Config()

        self.project = self.store.project(
            "Recovery fixture",
            "Verify isolated recovered candidate"
        )

        self.workspace = self.work.path(self.project)

        self.source = self.workspace / "calculator.py"
        self.source.write_text("value = 0\n")

        tests = self.workspace / "tests"
        tests.mkdir()

        self.protected = tests / "test_original.py"
        self.protected.write_text(
            "ORIGINAL_CONTENT = True\n"
        )

        self.task_id = self.store.submit(
            self.project,
            "Recovery fixture",
            "Modify source and verify",
            "work",
            1
        )

        def interrupted(task, session, workspace, prompt):
            self.source.write_text("value = 1\n")
            return Result("task_request_limit")

        controller = Controller(
            self.cfg,
            self.store,
            SimpleNamespace(),
            SimpleNamespace(execute=interrupted)
        )

        controller.run(once=True)

        task = self.store.task(self.task_id)

        self.assertEqual(task["status"], "blocked")

        self.digest = self.work.checkpoint(self.project)

        self.verifications = 0
        self.verify_result = (True, "unittest_passed=1")
        self.mutate = False

    def authorize(self, digest=None):
        policy = {
            "checkpoint": digest or self.digest,
            "expected_tests": 1
        }

        with self.store.tx() as c:
            self.store.put(
                c,
                "verify_recovery:" + str(self.task_id),
                json.dumps(policy)
            )

    def retry(self):
        with redirect_stdout(io.StringIO()):
            rc = cli_main([
                "--state",
                str(self.store.root),
                "retry",
                str(self.task_id)
            ])

        self.assertIn(rc, (0, None))

    def run_recovery(self):
        def forbidden(*args, **kwargs):
            self.fail("Paid worker or planner must not be invoked")

        def verify(task, workspace):
            self.verifications += 1

            self.assertEqual(
                task["_expected_test_count"], 1
            )

            if self.mutate:
                self.source.write_text("value = 999\n")

            return self.verify_result

        runner = SimpleNamespace(
            execute=forbidden,
            verify=verify
        )

        planner = SimpleNamespace(decide=forbidden)

        controller = Controller(
            self.cfg,
            self.store,
            planner,
            runner
        )

        controller.run(once=True)

        return self.store.task(self.task_id)

    def test_verified_candidate_succeeds_without_api(self):
        self.authorize()
        self.retry()

        task = self.run_recovery()

        self.assertEqual(task["status"], "succeeded")
        self.assertEqual(task["reason"], "unittest_passed=1")
        self.assertEqual(task["attempts"], 2)
        self.assertEqual(self.verifications, 1)

        self.assertFalse(
            self.store.read("SELECT id FROM api_requests")
        )

    def test_wrong_checkpoint_fails_closed(self):
        self.authorize("0" * 64)
        self.retry()

        task = self.run_recovery()

        self.assertEqual(task["status"], "blocked")
        self.assertEqual(task["reason"], "invalid_recovery_policy")
        self.assertEqual(self.verifications, 0)

    def test_wrong_test_count_is_rejected(self):
        self.authorize()
        self.retry()

        self.verify_result = (
            True,
            "unittest_passed=999"
        )

        task = self.run_recovery()

        self.assertEqual(task["status"], "blocked")
        self.assertEqual(task["reason"], "verification_failed")

    def test_changed_protected_tests_are_rejected(self):
        self.protected.write_text(
            "ORIGINAL_CONTENT = False\n"
        )

        self.authorize()
        self.retry()

        task = self.run_recovery()

        self.assertEqual(task["status"], "blocked")
        self.assertEqual(self.verifications, 0)

    def test_mutating_verifier_is_rejected(self):
        self.authorize()
        self.retry()
        self.mutate = True

        task = self.run_recovery()

        self.assertEqual(task["status"], "blocked")
        self.assertEqual(task["reason"], "verification_failed")


if __name__ == "__main__":
    unittest.main()
