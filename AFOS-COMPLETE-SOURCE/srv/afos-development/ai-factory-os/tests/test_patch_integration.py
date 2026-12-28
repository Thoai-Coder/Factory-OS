import unittest
from unittest.mock import Mock, patch

from ai_factory.patch_hook import handle_failure
from ai_factory.workspace import inventory
from ai_factory.patch_promotion import digest_inventory

import test_patch_transaction_bridge as fixture_module


class PatchIntegrationTests(unittest.TestCase):

    def setUp(self):
        # Reuse the real SQLite and workspace fixture.
        self.fixture = fixture_module.PatchTransactionBridgeTests(
            "test_real_verified_promotion"
        )

        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()

        f = self.fixture

        self.store = f.store
        self.workspace = f.workspace
        self.task_id = f.task

        self.controller = Mock()
        self.controller.store = self.store
        self.controller.workspace = f.manager
        self.controller.stopping = False

        self.controller.cfg.max_sessions = 20
        self.controller.cfg.max_no_progress = 10

        self.original_tests = {
            name: digest
            for name, digest in f.baseline.items()
            if name.startswith("tests/")
        }

        self.policy = {
            "expected_tests": 1,
            "allowed_paths": {"src/value.py"},
        }

        def valid_scope(policy, current):
            if set(current) != set(f.baseline):
                return False

            changed = {
                name
                for name in current
                if current[name] != f.baseline[name]
            }

            return changed <= policy["allowed_paths"]

        self.controller._acceptance_scope_valid.side_effect = (
            valid_scope
        )

        with self.store.tx() as conn:
            self.store.put(
                conn,
                "direct_patch_enabled",
                "1",
            )

            self.store.put(
                conn,
                "direct_patch_export:" + str(self.task_id),
                "1",
            )

        self.ledger = self.store.read(
            "SELECT * FROM api_requests"
        )

    def handle(self):
        return handle_failure(
            self.controller,
            self.store.task(self.task_id),
            self.policy,
            self.workspace,
            self.original_tests,
        )

    def verified_dispatch(self, *args, **kwargs):
        # Real filesystem promotion, independent
        # sandbox verification and SQLite commit.
        result = self.fixture.promote()

        assert result["sqlite_committed"] is True

        return {
            "status": "verified",
            "reason": "direct_patch_verified",
            "session_id": self.fixture.session,
            "checkpoint": self.fixture.after,
            "evidence": "unittest_passed=1",
            "fallback_allowed": False,
        }

    def test_verified_patch_finishes_real_task(self):
        with patch(
            "ai_factory.patch_hook.dispatch",
            side_effect=self.verified_dispatch,
        ):
            self.assertTrue(self.handle())

        task = self.store.task(self.task_id)

        self.assertEqual(task["status"], "succeeded")
        self.assertEqual(
            task["last_hash"],
            self.fixture.after,
        )

        self.assertEqual(
            inventory(self.workspace),
            self.fixture.proposed,
        )

    def test_verified_patch_preserves_task_identity(self):
        before = self.store.task(self.task_id)

        with patch(
            "ai_factory.patch_hook.dispatch",
            side_effect=self.verified_dispatch,
        ):
            self.assertTrue(self.handle())

        after = self.store.task(self.task_id)

        self.assertEqual(after["id"], before["id"])
        self.assertEqual(
            after["attempts"],
            before["attempts"],
        )

    def test_verified_patch_preserves_api_ledger(self):
        with patch(
            "ai_factory.patch_hook.dispatch",
            side_effect=self.verified_dispatch,
        ):
            self.assertTrue(self.handle())

        self.assertEqual(
            self.store.read(
                "SELECT * FROM api_requests"
            ),
            self.ledger,
        )

    def test_verified_patch_preserves_tests(self):
        with patch(
            "ai_factory.patch_hook.dispatch",
            side_effect=self.verified_dispatch,
        ):
            self.assertTrue(self.handle())

        current = inventory(self.workspace)

        for name, digest in self.original_tests.items():
            self.assertEqual(current[name], digest)

    def test_verified_patch_closes_session(self):
        with patch(
            "ai_factory.patch_hook.dispatch",
            side_effect=self.verified_dispatch,
        ):
            self.assertTrue(self.handle())

        rows = self.store.read(
            "SELECT * FROM sessions WHERE id=?",
            (self.fixture.session,),
        )

        self.assertEqual(len(rows), 1)
        self.assertIsNotNone(rows[0]["ended"])

    def test_disabled_does_not_dispatch(self):
        with self.store.tx() as conn:
            self.store.put(
                conn,
                "direct_patch_enabled",
                "0",
            )

        with patch(
            "ai_factory.patch_hook.dispatch"
        ) as dispatch:
            self.assertFalse(self.handle())
            dispatch.assert_not_called()

        self.assertEqual(
            inventory(self.workspace),
            self.fixture.baseline,
        )

    def test_deferred_blocks_without_source_change(self):
        with patch(
            "ai_factory.patch_hook.dispatch",
            return_value={
                "status": "deferred",
                "fallback_allowed": False,
            },
        ) as dispatch:
            self.assertTrue(self.handle())
            dispatch.assert_called_once()

        self.assertEqual(
            self.store.task(self.task_id)["status"],
            "blocked",
        )

        self.assertEqual(
            inventory(self.workspace),
            self.fixture.baseline,
        )

    def test_uncommitted_evidence_cannot_finish_task(self):
        with patch(
            "ai_factory.patch_hook.dispatch",
            return_value={
                "status": "verified",
                "fallback_allowed": False,
                "session_id": self.fixture.session,
                "checkpoint": digest_inventory(
                    self.fixture.baseline
                ),
                "evidence": "unittest_passed=1",
            },
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                "patch_commit_missing",
            ):
                self.handle()

        self.assertNotEqual(
            self.store.task(self.task_id)["status"],
            "succeeded",
        )

    def test_committed_checkpoint_survives_reopen(self):
        with patch(
            "ai_factory.patch_hook.dispatch",
            side_effect=self.verified_dispatch,
        ):
            self.assertTrue(self.handle())

        from ai_factory.store import Store

        reopened = Store(self.store.root)

        task = reopened.task(self.task_id)

        self.assertEqual(task["status"], "succeeded")
        self.assertEqual(
            task["last_hash"],
            self.fixture.after,
        )

        self.assertEqual(
            reopened.read(
                "SELECT * FROM api_requests"
            ),
            self.ledger,
        )

    def test_no_pending_journal_after_success(self):
        with patch(
            "ai_factory.patch_hook.dispatch",
            side_effect=self.verified_dispatch,
        ):
            self.assertTrue(self.handle())

        self.assertIsNone(
            self.fixture.bridge.journal.read(
                self.fixture.project
            )
        )


# Prevent unittest discovery from counting the
# imported fixture class as a second test suite.
