import unittest

from unittest.mock import Mock, patch

import test_patch_end_to_end as fixture_module

from ai_factory.patch_recovery import (
    verify_committed_recovery,
)
from ai_factory.workspace import inventory


class PatchCommittedRecoveryTests(unittest.TestCase):

    def setUp(self):
        self.f = fixture_module.PatchEndToEndTests(
            "test_complete_repair"
        )

        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def committed(self):
        f = self.f

        # Simulate interruption after durable commit
        # but before the task completion transaction.
        with patch.object(
            f.store,
            "finish",
            side_effect=InterruptedError(
                "offline simulated interruption"
            ),
        ):
            with f.transport():
                with self.assertRaises(InterruptedError):
                    f.handle()

        self.assertEqual(
            f.store.task(f.task)["status"],
            "running",
        )

    def verify(self):
        f = self.f

        return verify_committed_recovery(
            f.controller,
            f.store.task(f.task),
            f.policy,
        )

    def test_valid_commit_reverified(self):
        self.committed()

        before = self.f.ledger()
        result = self.verify()

        self.assertEqual(result["status"], "verified")
        self.assertFalse(result["task_completed"])
        self.assertFalse(result["fallback_allowed"])
        self.assertEqual(self.f.ledger(), before)

    def test_recovery_does_not_finish_task(self):
        self.committed()
        self.verify()

        self.assertEqual(
            self.f.store.task(self.f.task)["status"],
            "running",
        )

    def test_uncommitted_task_denied(self):
        result = self.verify()

        self.assertEqual(result["status"], "blocked")
        self.assertEqual(self.f.ledger(), [])

    def test_operator_stop_denied(self):
        self.committed()
        self.f.controller.stopping = True

        result = self.verify()

        self.assertEqual(
            result["reason"], "operator_stop"
        )

    def test_missing_policy_denied(self):
        self.committed()

        result = verify_committed_recovery(
            self.f.controller,
            self.f.store.task(self.f.task),
            None,
        )

        self.assertEqual(
            result["reason"],
            "recovery_policy_missing",
        )

    def test_workspace_mutation_denied(self):
        self.committed()

        target = self.f.workspace / "src/value.py"
        target.write_text("value = 999\n")

        result = self.verify()

        self.assertEqual(result["status"], "blocked")

    def test_scope_denial(self):
        self.committed()

        self.f.controller._acceptance_scope_valid.side_effect = (
            lambda policy, current: False
        )

        result = self.verify()

        self.assertEqual(result["status"], "blocked")

    def test_failed_reverification_denied(self):
        self.committed()

        with patch(
            "ai_factory.patch_recovery.IndependentPatchVerifier"
        ) as verifier:
            verifier.return_value = Mock(
                return_value=(
                    False, "verification_failed"
                )
            )

            result = self.verify()

        self.assertEqual(
            result["reason"],
            "recovery_verification_failed",
        )

    def test_reverification_preserves_workspace(self):
        self.committed()

        before = inventory(self.f.workspace)

        self.verify()

        self.assertEqual(
            inventory(self.f.workspace), before
        )

    def test_repeated_recovery_preserves_ledger(self):
        self.committed()

        before = self.f.ledger()

        first = self.verify()
        second = self.verify()

        self.assertEqual(first, second)
        self.assertEqual(self.f.ledger(), before)


    def auto_recover(self):
        from ai_factory.patch_recovery import (
            recover_committed_tasks,
        )

        return recover_committed_tasks(
            self.f.controller
        )

    def prepare_auto_recovery(self):
        self.committed()

        self.f.controller._test_acceptance_policy.return_value = (
            self.f.policy
        )

    def test_auto_finish_committed_task(self):
        self.prepare_auto_recovery()

        self.assertEqual(self.auto_recover(), 1)

        task = self.f.store.task(self.f.task)

        self.assertEqual(task["status"], "succeeded")
        self.assertIn("unittest_passed=1", task["reason"])

    def test_auto_finish_preserves_attempts(self):
        self.prepare_auto_recovery()

        before = self.f.store.task(self.f.task)

        self.auto_recover()

        after = self.f.store.task(self.f.task)

        for field in (
            "id", "attempts", "rotations", "stale", "last_hash"
        ):
            self.assertEqual(before[field], after[field])

    def test_auto_finish_preserves_api_ledger(self):
        self.prepare_auto_recovery()

        before = self.f.ledger()

        self.auto_recover()

        self.assertEqual(self.f.ledger(), before)

    def test_auto_finish_is_idempotent(self):
        self.prepare_auto_recovery()

        self.assertEqual(self.auto_recover(), 1)
        self.assertEqual(self.auto_recover(), 0)

    def test_auto_finish_survives_generic_recovery(self):
        self.prepare_auto_recovery()

        self.assertEqual(self.auto_recover(), 1)

        self.f.store.recover()

        self.assertEqual(
            self.f.store.task(self.f.task)["status"],
            "succeeded",
        )

    def test_auto_finish_missing_policy(self):
        self.prepare_auto_recovery()

        self.f.controller._test_acceptance_policy.return_value = None

        self.assertEqual(self.auto_recover(), 0)

        self.assertEqual(
            self.f.store.task(self.f.task)["status"],
            "running",
        )

    def test_auto_finish_operator_stop(self):
        self.prepare_auto_recovery()

        self.f.controller.stopping = True

        self.assertEqual(self.auto_recover(), 0)

    def test_auto_finish_operator_pause(self):
        self.prepare_auto_recovery()

        with self.f.store.tx() as conn:
            self.f.store.put(conn, "paused", "1")

        self.assertEqual(self.auto_recover(), 0)

        self.f.store.recover()

        self.assertEqual(
            self.f.store.task(self.f.task)["status"],
            "paused",
        )

    def test_auto_finish_operator_cancel(self):
        self.prepare_auto_recovery()

        with self.f.store.tx() as conn:
            conn.execute(
                "UPDATE tasks SET desired='cancel' WHERE id=?",
                (self.f.task,),
            )

        self.assertEqual(self.auto_recover(), 0)

        self.f.store.recover()

        self.assertEqual(
            self.f.store.task(self.f.task)["status"],
            "cancelled",
        )

    def test_auto_finish_mutated_workspace_denied(self):
        self.prepare_auto_recovery()

        target = self.f.workspace / "src/value.py"
        target.write_text("value = 999\\n")

        self.assertEqual(self.auto_recover(), 0)

    def test_auto_finish_invalid_scope_denied(self):
        self.prepare_auto_recovery()

        self.f.controller._acceptance_scope_valid.side_effect = (
            lambda policy, current: False
        )

        self.assertEqual(self.auto_recover(), 0)

    def test_auto_finish_open_session_denied(self):
        self.prepare_auto_recovery()

        session = self.f.store.new_session(self.f.task)
        self.assertIsNotNone(session)

        self.assertEqual(self.auto_recover(), 0)

    def test_auto_finish_changed_policy_denied(self):
        self.prepare_auto_recovery()

        changed = dict(self.f.policy)
        changed["expected_tests"] = 2

        self.f.controller._test_acceptance_policy.side_effect = [
            self.f.policy,
            changed,
        ]

        self.assertEqual(self.auto_recover(), 0)

    def test_auto_finish_without_commit_denied(self):
        self.assertEqual(self.auto_recover(), 0)

        self.assertEqual(self.f.ledger(), [])
