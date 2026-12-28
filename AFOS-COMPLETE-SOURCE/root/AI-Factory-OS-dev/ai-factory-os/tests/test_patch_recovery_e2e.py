import unittest

from unittest.mock import patch

import test_patch_end_to_end as fixture_module

from ai_factory.store import Store
from ai_factory.workspace import Workspace, inventory
from ai_factory.feedback_store import load_feedback
from ai_factory.patch_transaction_bridge import (
    PatchTransactionBridge,
)


class PatchRecoveryE2ETests(unittest.TestCase):

    def setUp(self):
        self.f = fixture_module.PatchEndToEndTests(
            "test_complete_repair"
        )

        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def reopen(self):
        f = self.f

        f.store = Store(f.store.root)
        f.manager = Workspace(f.store.root)

        f.controller.store = f.store
        f.controller.workspace = f.manager
        f.provider.store = f.store

    def test_feedback_survives_reopen(self):
        f = self.f

        before = load_feedback(
            f.store,
            f.task,
            f.checkpoint,
        )

        self.assertIsNotNone(before)

        self.reopen()

        after = load_feedback(
            f.store,
            f.task,
            f.checkpoint,
        )

        self.assertEqual(before, after)

    def test_repair_after_reopen(self):
        f = self.f

        before = f.store.task(f.task)

        self.reopen()

        with f.transport():
            self.assertTrue(f.handle())

        after = f.store.task(f.task)

        self.assertEqual(after["status"], "succeeded")
        self.assertEqual(after["id"], before["id"])
        self.assertEqual(
            after["attempts"],
            before["attempts"],
        )

        self.assertEqual(len(f.ledger()), 1)
        self.assertEqual(len(f.requests), 1)

    def test_export_revocation_survives_reopen(self):
        f = self.f

        with f.store.tx() as conn:
            f.store.put(
                conn,
                "direct_patch_export:" + str(f.task),
                "0",
            )

        self.reopen()

        with f.transport() as transport:
            self.assertFalse(f.handle())
            transport.assert_not_called()

        f.assert_original()
        self.assertEqual(f.ledger(), [])

    def test_failed_repair_ledger_survives_reopen(self):
        f = self.f

        with f.transport("value = 3\n"):
            self.assertTrue(f.handle())

        before = f.ledger()

        self.assertEqual(len(before), 1)

        self.reopen()

        self.assertEqual(f.ledger(), before)
        self.assertEqual(
            f.store.task(f.task)["status"],
            "blocked",
        )

        f.assert_original()

    def test_provider_backoff_survives_reopen(self):
        f = self.f

        with f.transport(status=503):
            self.assertTrue(f.handle())

        until = float(f.store.setting("api_until"))

        self.assertGreater(until, f.store.clock())

        before = f.ledger()

        self.reopen()

        self.assertEqual(
            float(f.store.setting("api_until")),
            until,
        )

        self.assertEqual(f.ledger(), before)
        f.assert_original()

    def test_task_budget_prevents_request(self):
        f = self.f

        session = f.store.new_session(f.task)

        for _ in range(f.cfg.max_requests_per_task):
            request = f.store.reserve(
                f.cfg,
                f.task,
                session,
                "controller",
                100,
            )

            f.store.complete_request(
                request,
                "ok",
                {},
            )

        f.store.session_end(
            f.task,
            session,
            "context_rotate",
            f.checkpoint,
            "",
        )

        before = f.ledger()

        self.reopen()

        with f.transport() as transport:
            self.assertTrue(f.handle())
            transport.assert_not_called()

        self.assertEqual(f.ledger(), before)
        f.assert_original()

        self.assertNotEqual(
            f.store.task(f.task)["status"],
            "succeeded",
        )

    def test_committed_repair_recovery_is_idempotent(self):
        f = self.f

        with f.transport():
            self.assertTrue(f.handle())

        before = inventory(f.workspace)
        ledger = f.ledger()

        self.reopen()

        bridge = PatchTransactionBridge(
            f.store,
            f.manager,
        )

        bridge.recover_all()
        bridge.recover_all()

        self.assertEqual(
            inventory(f.workspace),
            before,
        )

        self.assertEqual(f.ledger(), ledger)

        self.assertEqual(
            f.store.task(f.task)["status"],
            "succeeded",
        )

    def test_operator_stop_prevents_request(self):
        f = self.f

        self.reopen()

        f.controller.stopping = True

        with f.transport() as transport:
            self.assertTrue(f.handle())
            transport.assert_not_called()

        self.assertEqual(f.ledger(), [])
        f.assert_original()

        self.assertEqual(
            f.store.task(f.task)["status"],
            "paused",
        )
