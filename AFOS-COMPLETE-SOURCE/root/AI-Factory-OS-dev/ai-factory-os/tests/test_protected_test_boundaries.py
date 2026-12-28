"""Protected test checks at every worker completion boundary."""

import tempfile
import unittest

from types import SimpleNamespace

from ai_factory.config import Config
from ai_factory.controller import Controller
from ai_factory.runner import Result
from ai_factory.store import Store
from ai_factory.workspace import Workspace


class ProtectedTestBoundaryTests(unittest.TestCase):

    def check_boundary(self, result, session_reason):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            cfg = Config(max_sessions=3)

            work = Workspace(store.root)

            project = store.project(
                "Protected tests fixture",
                "Preserve protected tests."
            )

            workspace = work.path(project)

            tests = workspace / "tests"
            tests.mkdir()

            protected = tests / "test_original.py"

            protected.write_text(
                "ORIGINAL_PROTECTED_CONTENT = True\n"
            )

            work.checkpoint(project)

            task_id = store.submit(
                project,
                "Boundary fixture",
                "Perform an isolated test step.",
                "work",
                1
            )

            worker_calls = []

            def execute(task, session, workspace, prompt):
                worker_calls.append(session)

                protected.write_text(
                    "ORIGINAL_PROTECTED_CONTENT = False\n"
                )

                return result

            def verify(*args, **kwargs):
                self.fail(
                    "Verifier must not accept modified protected tests"
                )

            runner = SimpleNamespace(
                execute=execute,
                verify=verify
            )

            controller = Controller(
                cfg,
                store,
                SimpleNamespace(),
                runner
            )

            controller.run(once=True)

            task = store.task(task_id)

            self.assertEqual(task["status"], "blocked")
            self.assertEqual(task["reason"], "verification_failed")
            self.assertEqual(len(worker_calls), 1)

            checkpoints = store.read("""
                SELECT evidence
                FROM checkpoints
                WHERE task_id=?
            """, (task_id,))

            self.assertTrue(
                any(
                    row["evidence"] == "existing_tests_changed"
                    for row in checkpoints
                )
            )

            sessions = store.read("""
                SELECT reason
                FROM sessions
                WHERE task_id=?
            """, (task_id,))

            self.assertEqual(len(sessions), 1)
            self.assertEqual(
                sessions[0]["reason"],
                session_reason
            )

    def test_protected_tests_checked_on_request_limit(self):
        self.check_boundary(
            Result("task_request_limit"),
            "task_request_limit"
        )

    def test_protected_tests_checked_on_context_rotation(self):
        self.check_boundary(
            Result("context_rotate"),
            "context_rotate"
        )

    def test_protected_tests_checked_on_timeout(self):
        self.check_boundary(
            Result("timeout"),
            "timeout"
        )

    def test_protected_tests_checked_on_continue(self):
        self.check_boundary(
            Result("ok", "continue", "fixture"),
            "verification_failed"
        )

    def test_protected_tests_checked_on_done(self):
        self.check_boundary(
            Result("ok", "done", "fixture"),
            "verification_failed"
        )


if __name__ == "__main__":
    unittest.main()
