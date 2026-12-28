"""Offline acceptance-policy fixtures. No live model calls."""

import json
import tempfile
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ai_factory.config import Config
from ai_factory.controller import Controller
from ai_factory.provider import MockAI
from ai_factory.runner import CodexRunner, Result
from ai_factory.store import Store
from ai_factory.workspace import Workspace


class FixtureRunner:
    def __init__(self, cfg, store, mode="normal"):
        self.cfg = cfg
        self.store = store
        self.mode = mode
        self.workers = 0
        self.verifications = 0

    def execute(self, task, session, workspace, prompt):
        self.workers += 1

        request = self.store.reserve(
            self.cfg, task["id"], session,
            "offline_fixture", 10
        )

        self.store.complete_request(request, "ok")

        (workspace / "src/value.py").write_text("value = 1")

        if self.mode == "tamper":
            (workspace / "tests/test_value.py").write_text(
                "# modified protected test"
            )

        if self.mode == "scope":
            (workspace / "unexpected.txt").write_text("unexpected")

        if self.workers == 1:
            return Result("context_rotate")

        return Result("ok", "done", "offline fixture")

    def verify(self, task, workspace):
        self.verifications += 1

        if self.mode == "first_failure" and self.verifications == 1:
            return False, "verification_failed"

        return True, "unittest_passed=3"


class TrustedFixtureRunner(FixtureRunner):
    signed = True

    def verify(self, task, workspace):
        ok, evidence = super().verify(task, workspace)
        from ai_factory.completion_contract import issue_verification
        from ai_factory.workspace import inventory, inventory_digest

        digest = inventory_digest(inventory(workspace))
        self.last_verifier_evidence = issue_verification(
            task_id=task["id"],
            session_id=task.get("_session_id", ""),
            attempt=task["attempts"],
            candidate_digest=digest,
            verification_digest=digest,
            outcome="passed" if ok else "failed",
            mode="real",
            process_exit=0 if ok else 1,
            expected_tests=3,
            actual_tests=3,
            evidence=evidence,
            verifier_id="independent_fixture_verifier",
        )
        if self.signed:
            from tests.completion_fixture import sign_fixture
            self.last_verifier_evidence = sign_fixture(self.store, self.last_verifier_evidence)
        return ok, evidence


class VerifierFeedbackRunner(FixtureRunner):
    def __init__(self, cfg, store):
        super().__init__(cfg, store)
        self.prompts = []

    def execute(self, task, session, workspace, prompt):
        self.workers += 1
        self.prompts.append(prompt)
        request = self.store.reserve(
            self.cfg, task["id"], session, "offline_fixture", 10
        )
        self.store.complete_request(request, "ok")
        (workspace / "src/value.py").write_text(
            "value = 0" if self.workers == 1 else "value = 1"
        )
        return Result("ok", "done", "offline fixture")

    def verify(self, task, workspace):
        self.verifications += 1
        self.last_verifier_feedback = None

        if self.verifications == 1:
            from ai_factory.verifier_feedback import build_feedback

            self.last_verifier_feedback = build_feedback(
                b"FAIL: test_value (test_value.TestValue.test_value)\n"
                b"AssertionError: PRIVATE_FIXTURE_VALUE\n"
                b"Ran 3 tests\n"
                b"FAILED (failures=1)\n",
                rc=1,
                expected=3
            )

            return False, "verification_failed"
        return True, "unittest_passed=3"


class BoundaryAcceptanceTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.store = Store(self.tmp.name)
        self.cfg = Config(session_seconds=20)

        self.project = self.store.project(
            "boundary", "Verified bounded development"
        )

        self.task = self.store.submit(
            self.project, "Update value",
            "Change authorized source", "work", 1
        )

        self.work = Workspace(self.store.root)
        self.root = self.work.path(self.project)

        (self.root / "src").mkdir()
        (self.root / "tests").mkdir()

        (self.root / "src/value.py").write_text("value = 0")
        (self.root / "tests/test_value.py").write_text(
            "# protected offline fixture"
        )

        self.digest = self.work.checkpoint(self.project)

    def authorize(self, digest=None):
        with self.store.tx() as conn:
            self.store.put(
                conn,
                "test_acceptance:" + str(self.task),
                json.dumps({
                    "baseline_digest": digest or self.digest,
                    "expected_tests": 3,
                    "allowed_paths": ["src/value.py"]
                })
            )

    def execute_fixture(self, mode="normal"):
        runner = FixtureRunner(
            self.cfg, self.store, mode
        )

        Controller(
            self.cfg, self.store, MockAI(), runner
        ).run(once=True)

        return runner

    def test_authorized_boundary_completes_without_second_request(self):
        self.authorize()

        runner = self.execute_fixture()

        task = self.store.task(self.task)

        self.assertEqual(task["status"], "succeeded")
        self.assertEqual(task["reason"], "unittest_passed=3")
        self.assertEqual(runner.workers, 1)

        self.assertEqual(
            len(self.store.read("SELECT * FROM api_requests")),
            1
        )

    def test_trusted_fixture_verifies_completion(self):
        self.authorize()

        # Exercise the live verification branch entirely offline.
        cfg = SimpleNamespace(**{**vars(self.cfg), "mode": "offline_real_gate"})
        runner = TrustedFixtureRunner(cfg, self.store)
        Controller(cfg, self.store, MockAI(), runner).run(once=True)

        task = self.store.task(self.task)
        completion = self.store.completion(self.task)
        self.assertEqual(task["status"], "succeeded")
        self.assertEqual(completion["status"], "VERIFIED")
        self.assertEqual(completion["verification_mode"], "real")

    def test_simulation_cannot_redeem_even_a_signed_real_observation(self):
        self.authorize()
        runner = TrustedFixtureRunner(self.cfg, self.store)
        Controller(self.cfg, self.store, MockAI(), runner).run(once=True)
        self.assertEqual(self.store.task(self.task)["status"], "blocked")
        self.assertEqual(self.store.completion(self.task)["status"], "UNKNOWN")
        self.assertEqual(self.store.read("SELECT * FROM verification_receipts"), [])
        self.assertEqual(self.store.read("SELECT * FROM memories"), [])

    def test_self_declared_fixture_pass_is_unknown(self):
        self.authorize()

        # Exercise real-mode gates with a local, non-network runner.
        cfg = SimpleNamespace(**{**vars(self.cfg), "mode": "offline_real_gate"})
        runner = FixtureRunner(cfg, self.store)
        Controller(cfg, self.store, MockAI(), runner).run(once=True)
        completion = self.store.completion(self.task)
        self.assertEqual(self.store.task(self.task)["status"], "blocked")
        self.assertEqual(self.store.task(self.task)["reason"], "independent_verification_required")
        self.assertEqual(completion["status"], "UNKNOWN")
        self.assertEqual(completion["verification_status"], "missing")

    def test_public_real_observation_cannot_grant_success(self):
        self.authorize()
        runner = TrustedFixtureRunner(self.cfg, self.store)
        runner.signed = False
        Controller(self.cfg, self.store, MockAI(), runner).run(once=True)
        self.assertEqual(self.store.task(self.task)["status"], "blocked")
        self.assertEqual(self.store.completion(self.task)["status"], "UNKNOWN")
        self.assertEqual(self.store.read("SELECT * FROM memories"), [])

    def test_default_policy_still_requires_done(self):
        runner = self.execute_fixture()

        self.assertEqual(runner.workers, 2)
        self.assertEqual(runner.verifications, 1)
        self.assertEqual(
            self.store.task(self.task)["status"], "succeeded"
        )

    def test_failed_boundary_verification_continues(self):
        self.authorize()

        runner = self.execute_fixture("first_failure")

        self.assertEqual(runner.workers, 2)
        self.assertEqual(runner.verifications, 2)
        self.assertEqual(
            self.store.task(self.task)["status"], "succeeded"
        )

    def test_verifier_feedback_guides_bounded_followup_session(self):
        runner = VerifierFeedbackRunner(self.cfg, self.store)
        Controller(self.cfg, self.store, MockAI(), runner).run(once=True)

        task = self.store.task(self.task)
        self.assertEqual(task["status"], "succeeded")
        self.assertEqual(runner.workers, 2)
        self.assertEqual(runner.verifications, 2)
        self.assertIn("verifier_feedback", runner.prompts[1])
        self.assertIn("assertion", runner.prompts[1])
        self.assertNotIn("PRIVATE_FIXTURE_VALUE", runner.prompts[1])

        from ai_factory.feedback_store import load_feedback

        self.assertIsNone(
            load_feedback(
                self.store,
                self.task,
                task["last_hash"]
            )
        )
        self.assertEqual(task["attempts"], 1)
        self.assertEqual(len(self.store.read(
            "SELECT * FROM api_requests WHERE task_id=?", (self.task,)
        )), 2)

    def test_changed_protected_tests_are_rejected(self):
        self.authorize()

        runner = self.execute_fixture("tamper")

        self.assertEqual(runner.verifications, 0)
        self.assertEqual(
            self.store.task(self.task)["status"], "blocked"
        )

    def test_unauthorized_file_changes_are_rejected(self):
        self.authorize()

        runner = self.execute_fixture("scope")

        self.assertEqual(runner.verifications, 0)
        self.assertEqual(
            self.store.task(self.task)["status"], "blocked"
        )

    def test_invalid_policy_blocks_before_api(self):
        self.authorize("0" * 64)

        runner = self.execute_fixture()

        self.assertEqual(runner.workers, 0)

        self.assertEqual(
            self.store.task(self.task)["reason"],
            "invalid_test_acceptance_policy"
        )

        self.assertEqual(
            self.store.read("SELECT * FROM api_requests"), []
        )



    def test_scoped_prompt_excludes_unnecessary_context(self):
        self.authorize()

        runner = FixtureRunner(self.cfg, self.store)

        controller = Controller(
            self.cfg, self.store, MockAI(), runner
        )

        task = self.store.task(self.task)

        project = self.store.read(
            "SELECT * FROM projects WHERE id=?",
            (self.project,)
        )[0]

        policy = controller._test_acceptance_policy(task)

        prompt = controller._prompt(
            task, project, self.root, "context_rotate",
            policy=policy
        )

        context = json.loads(prompt.split(chr(10), 1)[1])

        self.assertEqual(
            context["allowed_paths"], ["src/value.py"]
        )

        self.assertEqual(context["expected_tests"], 3)
        self.assertEqual(context["task_id"], self.task)

        self.assertNotIn("files", context)
        self.assertNotIn("untrusted_memory", context)
        self.assertNotIn("untrusted_research", context)
        self.assertNotIn("untrusted_handoff", context)

        self.assertIn(
            "Do not write NEXT_TASK.md", prompt
        )

        self.assertIn(
            "run the full test suite", prompt
        )

    def test_boundary_diagnostics_do_not_expose_worker_text(self):
        runner = object.__new__(CodexRunner)

        runner.store = self.store
        runner.cfg = self.cfg

        gateway = SimpleNamespace(
            rotation_reason="context_rotate",
            failure=""
        )

        raw = json.dumps({
            "type": "item.completed",
            "item": {
                "type": "agent_message",
                "text": "PRIVATE_OFFLINE_FIXTURE_TEXT"
            }
        }).encode()

        with patch(
            "ai_factory.runner.bounded_process",
            return_value=(-9, raw, "context_rotate")
        ):
            result = runner._run(
                [],
                {"id": self.task},
                gateway
            )

        self.assertEqual(result.reason, "context_rotate")

        rows = self.store.read(
            "SELECT message FROM events "
            "WHERE kind='codex_boundary_diagnostic'"
        )

        self.assertEqual(len(rows), 1)

        report = json.loads(rows[0]["message"])

        self.assertEqual(
            report["events"]["item.completed"], 1
        )

        self.assertNotIn(
            "PRIVATE_OFFLINE_FIXTURE_TEXT",
            rows[0]["message"]
        )


class StrictNativeVerifierTests(unittest.TestCase):

    def test_strict_verifier_rejects_skips_and_wrong_count(self):
        import tempfile
        workspace_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(workspace_tmp.cleanup)
        workspace = Path(workspace_tmp.name)
        runner = object.__new__(CodexRunner)

        runner.store = SimpleNamespace(
            may_continue=lambda task_id: True
        )

        task = {
            "id": 1,
            "kind": "work",
            "attempts": 1,
            "_session_id": "strict-verifier-fixture",
            "_expected_test_count": 3
        }

        for output, expected in [
            (b"Ran 3 tests\n\nOK\n", True),
            (b"Ran 2 tests\n\nOK\n", False),
            (b"Ran 3 tests\n\nOK (skipped=1)\n", False)
        ]:
            with self.subTest(output=output):
                with patch(
                    "ai_factory.runner.sandbox_args",
                    return_value=[]
                ), patch(
                    "ai_factory.runner.bounded_process",
                    return_value=(0, output, "")
                ):
                    ok, evidence = runner.verify(
                        task, workspace
                    )

                    self.assertEqual(ok, expected)
