import os
import signal
import unittest

from unittest.mock import patch

import test_batch_bridge as fixtures

from ai_factory.batch_bridge import BatchBridge
from ai_factory.batch_restart import recover_known_batch
from ai_factory.controller import worker_lock
from ai_factory.store import Store
from ai_factory.workspace import Workspace, inventory
from ai_factory.patch_promotion import atomic_write


class BatchSigkillTests(unittest.TestCase):

    def setUp(self):
        fixture = fixtures.BatchBridgeTests(
            methodName="test_real_store_commit"
        )

        self.addCleanup(fixture.doCleanups)
        fixture.setUp()

        self.f = fixture

    @staticmethod
    def kill_self():
        os.kill(
            os.getpid(),
            signal.SIGKILL,
        )

    def crash(self, action):
        pid = os.fork()

        if pid == 0:
            try:
                action()
            except BaseException:
                os._exit(90)

            os._exit(91)

        waited, status = os.waitpid(pid, 0)

        self.assertEqual(waited, pid)

        self.assertTrue(
            os.WIFSIGNALED(status),
            "Child did not reach crash point",
        )

        self.assertEqual(
            os.WTERMSIG(status),
            signal.SIGKILL,
        )

    def reopen(self):
        f = self.f

        f.store = Store(
            str(f.store.root)
        )

        f.manager = Workspace(
            f.store.root
        )

        f.bridge = BatchBridge(
            f.store,
            f.manager,
        )

    def recover(self):
        f = self.f

        with worker_lock(f.store.root):
            return recover_known_batch(
                f.bridge,
                f.record,
                scope=f.scope,
            )

    def assert_rolled_back(self):
        f = self.f

        self.assertEqual(
            inventory(f.work),
            f.before,
        )

        self.assertEqual(
            f.state(),
            "rolled_back",
        )

        self.assertIsNone(
            f.bridge.journal.read(
                f.project
            )
        )

        self.assertEqual(
            f.store.task(f.task)["last_hash"],
            f.before_digest,
        )

        self.assertNotEqual(
            f.store.task(f.task)["status"],
            "succeeded",
        )

        self.assertEqual(f.ledger(), [])

    def crash_at(self, point):
        f = self.f

        def action():
            if point == "sqlite_prepared":
                original = (
                    f.bridge.commits.prepare
                )

                def interrupted(*args, **kwargs):
                    original(*args, **kwargs)
                    self.kill_self()

                with patch.object(
                    f.bridge.commits,
                    "prepare",
                    interrupted,
                ):
                    f.promote()

            elif point == "journal_prepared":
                original = (
                    f.bridge.journal.prepare
                )

                def interrupted(*args, **kwargs):
                    original(*args, **kwargs)
                    self.kill_self()

                with patch.object(
                    f.bridge.journal,
                    "prepare",
                    interrupted,
                ):
                    f.promote()

            elif point in (
                "first_write",
                "last_write",
            ):
                count = 0

                def interrupted(
                    target,
                    data,
                    mode,
                ):
                    nonlocal count

                    atomic_write(
                        target,
                        data,
                        mode,
                    )

                    count += 1

                    required = (
                        1 if point == "first_write"
                        else 2
                    )

                    if count == required:
                        self.kill_self()

                with patch(
                    "ai_factory.batch_bridge.atomic_write",
                    side_effect=interrupted,
                ):
                    f.promote()

            elif point == "sqlite_committed":
                from ai_factory import batch_bridge

                original = (
                    batch_bridge.confirm_batch
                )

                def interrupted(*args, **kwargs):
                    original(*args, **kwargs)
                    self.kill_self()

                with patch.object(
                    batch_bridge,
                    "confirm_batch",
                    interrupted,
                ):
                    f.promote()

            elif point == "journal_cleared":
                original = (
                    f.bridge.journal.clear
                )

                def interrupted(*args, **kwargs):
                    original(*args, **kwargs)
                    self.kill_self()

                with patch.object(
                    f.bridge.journal,
                    "clear",
                    interrupted,
                ):
                    f.promote()

            else:
                raise ValueError(
                    "unknown_crash_point"
                )

        self.crash(action)
        self.reopen()

    def test_sigkill_after_sqlite_prepare(self):
        self.crash_at("sqlite_prepared")

        self.assertIsNone(
            self.f.bridge.journal.read(
                self.f.project
            )
        )

        self.recover()
        self.assert_rolled_back()

    def test_sigkill_after_journal_prepare(self):
        self.crash_at("journal_prepared")

        self.assertIsNotNone(
            self.f.bridge.journal.read(
                self.f.project
            )
        )

        self.recover()
        self.assert_rolled_back()

    def test_sigkill_after_first_write(self):
        self.crash_at("first_write")

        current = inventory(self.f.work)

        self.assertNotEqual(
            current,
            self.f.before,
        )

        self.assertNotEqual(
            current,
            self.f.after,
        )

        self.recover()
        self.assert_rolled_back()

    def test_sigkill_after_last_write(self):
        self.crash_at("last_write")

        self.assertEqual(
            inventory(self.f.work),
            self.f.after,
        )

        self.recover()
        self.assert_rolled_back()

    def test_sigkill_after_sqlite_commit(self):
        self.crash_at("sqlite_committed")

        result = self.recover()

        self.assertEqual(
            result["status"],
            "committed_preserved",
        )

        self.assertEqual(
            inventory(self.f.work),
            self.f.after,
        )

        self.assertEqual(
            self.f.state(),
            "committed",
        )

        self.assertEqual(
            self.f.ledger(),
            [],
        )

    def test_sigkill_after_journal_clear(self):
        self.crash_at("journal_cleared")

        result = self.recover()

        self.assertEqual(
            result["status"],
            "committed_preserved",
        )

        self.assertEqual(
            inventory(self.f.work),
            self.f.after,
        )

    def test_sigkill_during_rollback(self):
        self.crash_at("last_write")

        def action():
            from ai_factory import batch_restore

            original = (
                batch_restore.atomic_write
            )

            def interrupted(*args, **kwargs):
                original(*args, **kwargs)
                self.kill_self()

            with patch.object(
                batch_restore,
                "atomic_write",
                interrupted,
            ):
                self.recover()

        self.crash(action)
        self.reopen()

        self.recover()
        self.assert_rolled_back()

    def test_recovery_is_idempotent(self):
        self.crash_at("first_write")

        self.recover()
        self.assert_rolled_back()

        result = self.recover()

        self.assertEqual(
            result["status"],
            "original_preserved",
        )

        self.assert_rolled_back()

    def test_missing_journal_partial_write_denied(self):
        self.crash_at("first_write")

        f = self.f

        f.bridge.journal.clear(
            f.project,
            expected_record=f.record,
        )

        current = inventory(f.work)

        with self.assertRaisesRegex(
            ValueError,
            "batch_journal_missing",
        ):
            self.recover()

        self.assertEqual(
            inventory(f.work),
            current,
        )

        self.assertEqual(
            f.state(),
            "prepared",
        )

    def test_unknown_file_version_denied(self):
        self.crash_at("first_write")

        f = self.f

        (f.work / f.a).write_text(
            "a = 999\n"
        )

        current = inventory(f.work)

        with self.assertRaises(ValueError):
            self.recover()

        self.assertEqual(
            inventory(f.work),
            current,
        )

        self.assertEqual(
            f.state(),
            "prepared",
        )

        self.assertEqual(f.ledger(), [])
