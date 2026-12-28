"""Real process termination tests using isolated fixture state."""

import os
import signal
import traceback
import unittest

from pathlib import Path
from unittest.mock import patch

import test_patch_end_to_end as fixture_module

from ai_factory.store import Store
from ai_factory.workspace import Workspace, inventory
from ai_factory.patch_route import pin_route, route_pinned
from ai_factory.patch_route import block_reentry
from ai_factory.patch_cleanup import recover_candidates
from ai_factory.patch_recovery import recover_committed_tasks
from ai_factory.patch_transaction_bridge import PatchTransactionBridge


class PatchSigkillTests(unittest.TestCase):

    def setUp(self):
        self.assertNotEqual(os.geteuid(), 0)

        self.f = fixture_module.PatchEndToEndTests(
            "test_complete_repair"
        )

        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def kill_self(self, *args, **kwargs):
        os.kill(os.getpid(), signal.SIGKILL)

    def crash(self, action):
        pid = os.fork()

        if pid == 0:
            try:
                action()
            except BaseException:
                traceback.print_exc()
                import sys
                sys.stderr.flush()
                os._exit(91)

            os._exit(92)

        # Only wait for our own isolated fixture child.
        _, status = os.waitpid(pid, 0)

        self.assertTrue(
            os.WIFSIGNALED(status),
            "child did not reach crash boundary: "
            + str(os.waitstatus_to_exitcode(status)),
        )

        self.assertEqual(
            os.WTERMSIG(status),
            signal.SIGKILL,
        )

    def reopen(self):
        f = self.f

        f.store = Store(f.store.root)
        f.manager = Workspace(f.store.root)

        f.controller.store = f.store
        f.controller.workspace = f.manager
        f.provider.store = f.store

        f.controller._test_acceptance_policy.return_value = (
            f.policy
        )

    def recover_commits(self):
        f = self.f

        bridge = PatchTransactionBridge(
            f.store, f.controller.workspace
        )

        bridge.recover_all()

        completed = recover_committed_tasks(
            f.controller
        )

        f.store.recover()
        recover_candidates(f.store.root)

        return completed

    def crash_after_commit(self):
        f = self.f

        def action():
            with patch.object(
                f.store,
                "finish",
                side_effect=self.kill_self,
            ):
                with f.transport():
                    f.handle()

        self.crash(action)
        self.reopen()

    def test_sigkill_after_route_pin(self):
        f = self.f
        before = inventory(f.workspace)

        def action():
            if not pin_route(f.store, f.task):
                os._exit(93)

            self.kill_self()

        self.crash(action)
        self.reopen()

        self.assertTrue(
            route_pinned(f.store, f.task)
        )

        self.assertEqual(
            inventory(f.workspace), before
        )

        self.assertEqual(f.ledger(), [])

    def test_sigkill_after_commit_auto_finish(self):
        self.crash_after_commit()

        f = self.f
        before = f.store.task(f.task)
        ledger = f.ledger()

        self.assertEqual(before["status"], "running")
        self.assertEqual(len(ledger), 1)

        self.assertEqual(self.recover_commits(), 1)

        after = f.store.task(f.task)

        self.assertEqual(after["status"], "succeeded")

        for field in (
            "id", "attempts", "rotations",
            "stale", "last_hash"
        ):
            self.assertEqual(
                before[field], after[field]
            )

        self.assertEqual(f.ledger(), ledger)

        self.assertEqual(
            (f.workspace / "src/value.py").read_text(),
            "value = 2\n",
        )

    def test_sigkill_recovery_is_idempotent(self):
        self.crash_after_commit()

        self.assertEqual(self.recover_commits(), 1)

        ledger = self.f.ledger()

        self.reopen()

        self.assertEqual(self.recover_commits(), 0)
        self.assertEqual(self.f.ledger(), ledger)

        self.assertEqual(
            self.f.store.task(self.f.task)["status"],
            "succeeded",
        )

    def test_sigkill_before_promotion(self):
        f = self.f
        before = inventory(f.workspace)

        def action():
            with patch(
                "ai_factory.patch_transaction_bridge."
                "PatchTransactionBridge.promote",
                side_effect=self.kill_self,
            ):
                with f.transport():
                    f.handle()

        self.crash(action)
        self.reopen()

        self.assertEqual(
            inventory(f.workspace), before
        )

        self.assertTrue(
            route_pinned(f.store, f.task)
        )

        self.assertEqual(len(f.ledger()), 1)

        self.assertEqual(self.recover_commits(), 0)

        self.assertEqual(
            inventory(f.workspace), before
        )

        self.assertNotEqual(
            f.store.task(f.task)["status"],
            "succeeded",
        )

        parent = (
            Path(f.store.root)
            / "direct-patch-candidates"
        )

        self.assertEqual(list(parent.iterdir()), [])

    def test_sigkill_candidate_cleanup(self):
        f = self.f

        parent = (
            Path(f.store.root)
            / "direct-patch-candidates"
        )

        candidate = parent / 'patch-candidate-aaaa0003'

        def action():
            parent.mkdir(mode=0o700, exist_ok=True)
            candidate.mkdir(mode=0o700)

            (candidate / "temporary.py").write_text(
                "value = 123\n"
            )

            self.kill_self()

        before = inventory(f.workspace)

        self.crash(action)
        self.reopen()

        self.assertTrue(candidate.exists())

        self.assertEqual(
            recover_candidates(f.store.root), 1
        )

        self.assertFalse(candidate.exists())

        self.assertEqual(
            inventory(f.workspace), before
        )

        self.assertEqual(
            recover_candidates(f.store.root), 0
        )

    def test_sigkill_reserved_request_preserved(self):
        f = self.f

        def action():
            session = f.store.new_session(f.task)

            if not session:
                os._exit(93)

            def interrupted_transport(*args, **kwargs):
                self.kill_self()

            with patch(
                "ai_factory.provider.http.client."
                "HTTPSConnection",
                side_effect=interrupted_transport,
            ):
                f.provider.send(
                    {
                        "model": f.provider.cfg.model,
                        "input": "offline crash fixture",
                        "store": False,
                        "stream": False,
                    },
                    task=f.task,
                    session=session,
                    purpose="direct_patch",
                )

        self.crash(action)
        self.reopen()

        rows = f.store.read(
            "SELECT status FROM api_requests "
            "WHERE task_id=?",
            (f.task,),
        )

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "reserved")

        f.store.recover()

        rows = f.store.read(
            "SELECT status FROM api_requests "
            "WHERE task_id=?",
            (f.task,),
        )

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "ambiguous")

    def test_sigkill_committed_operator_cancel(self):
        self.crash_after_commit()

        f = self.f

        with f.store.tx() as conn:
            conn.execute(
                "UPDATE tasks SET desired='cancel' WHERE id=?",
                (f.task,),
            )

        ledger = f.ledger()

        self.assertEqual(self.recover_commits(), 0)

        self.assertEqual(
            f.store.task(f.task)["status"],
            "cancelled",
        )

        self.assertEqual(f.ledger(), ledger)

    def test_sigkill_route_reentry_denied(self):
        f = self.f

        def action():
            if not pin_route(f.store, f.task):
                os._exit(93)

            self.kill_self()

        self.crash(action)
        self.reopen()

        # Exercise the same reentry guard used by Controller.
        # Task remains running in this isolated crash fixture.
        self.assertTrue(
            block_reentry(f.store, f.task)
        )

        self.assertEqual(
            f.store.task(f.task)["status"],
            "blocked",
        )

        self.assertEqual(f.ledger(), [])


    def crash_at_transaction(self, boundary):
        f = self.f

        from ai_factory.patch_commit import PatchCommit
        from ai_factory.promotion_journal import PromotionJournal
        from ai_factory import patch_promotion

        if boundary == "journal_prepared":
            original = PromotionJournal.prepare

            def interrupted(instance, *args, **kwargs):
                original(instance, *args, **kwargs)
                self.kill_self()

            target = patch.object(
                PromotionJournal,
                "prepare",
                interrupted,
            )

        elif boundary == "source_replaced":
            original = patch_promotion.atomic_write

            def interrupted(path, *args, **kwargs):
                original(path, *args, **kwargs)

                if Path(path) == f.workspace / "src/value.py":
                    self.kill_self()

            target = patch.object(
                patch_promotion,
                "atomic_write",
                interrupted,
            )

        elif boundary == "sqlite_committed":
            original = PatchCommit.confirm

            def interrupted(instance, *args, **kwargs):
                original(instance, *args, **kwargs)
                self.kill_self()

            target = patch.object(
                PatchCommit,
                "confirm",
                interrupted,
            )

        else:
            raise ValueError("unknown_crash_boundary")

        def action():
            with target:
                with f.transport():
                    f.handle()

        self.crash(action)
        self.reopen()

    def test_sigkill_after_journal_prepare(self):
        f = self.f
        baseline = inventory(f.workspace)

        self.crash_at_transaction("journal_prepared")

        self.assertEqual(
            inventory(f.workspace), baseline
        )

        ledger = f.ledger()
        self.assertEqual(len(ledger), 1)

        self.assertEqual(self.recover_commits(), 0)

        self.assertEqual(
            inventory(f.workspace), baseline
        )

        self.assertEqual(f.ledger(), ledger)

        self.assertNotEqual(
            f.store.task(f.task)["status"],
            "succeeded",
        )

    def test_sigkill_after_source_replace(self):
        f = self.f
        baseline = inventory(f.workspace)

        self.crash_at_transaction("source_replaced")

        self.assertNotEqual(
            inventory(f.workspace), baseline
        )

        ledger = f.ledger()

        self.assertEqual(self.recover_commits(), 0)

        self.assertEqual(
            inventory(f.workspace), baseline
        )

        self.assertEqual(f.ledger(), ledger)

        self.assertNotEqual(
            f.store.task(f.task)["status"],
            "succeeded",
        )

    def test_sigkill_after_sqlite_commit(self):
        self.crash_at_transaction("sqlite_committed")

        f = self.f
        ledger = f.ledger()
        committed = inventory(f.workspace)

        self.assertEqual(
            f.store.task(f.task)["status"],
            "running",
        )

        self.assertEqual(self.recover_commits(), 1)

        self.assertEqual(
            f.store.task(f.task)["status"],
            "succeeded",
        )

        self.assertEqual(
            inventory(f.workspace), committed
        )

        self.assertEqual(f.ledger(), ledger)

        self.assertEqual(self.recover_commits(), 0)

    def test_sigkill_rollback_can_resume(self):
        f = self.f
        baseline = inventory(f.workspace)

        self.crash_at_transaction("source_replaced")

        from ai_factory import promotion_journal

        original = promotion_journal.atomic_write

        def interrupted(path, *args, **kwargs):
            original(path, *args, **kwargs)

            if Path(path) == f.workspace / "src/value.py":
                self.kill_self()

        def action():
            with patch.object(
                promotion_journal,
                "atomic_write",
                interrupted,
            ):
                PatchTransactionBridge(
                    f.store, f.controller.workspace
                ).recover_all()

        self.crash(action)
        self.reopen()

        self.assertEqual(
            inventory(f.workspace), baseline
        )

        ledger = f.ledger()

        self.assertEqual(self.recover_commits(), 0)

        self.assertEqual(
            inventory(f.workspace), baseline
        )

        self.assertEqual(f.ledger(), ledger)

        self.assertNotEqual(
            f.store.task(f.task)["status"],
            "succeeded",
        )
