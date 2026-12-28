import unittest

from unittest.mock import patch

import test_batch_commit as fixtures
from ai_factory.batch_confirm import confirm_batch
from ai_factory.workspace import inventory


class BatchConfirmTests(unittest.TestCase):

    def setUp(self):
        fixture = fixtures.BatchCommitTests(
            methodName="test_prepare"
        )

        self.addCleanup(fixture.doCleanups)
        fixture.setUp()

        self.fixture = fixture

        with fixture.store.tx() as conn:
            conn.execute(
                "ALTER TABLE tasks ADD COLUMN "
                "stale INTEGER NOT NULL DEFAULT 0"
            )

            conn.execute(
                "ALTER TABLE tasks ADD COLUMN "
                "rotations INTEGER NOT NULL DEFAULT 0"
            )

            conn.execute(
                "ALTER TABLE checkpoints ADD COLUMN "
                "created REAL"
            )

        fixture.prepare()
        fixture.apply(fixture.a, fixture.b)

    def confirm(
        self,
        verifier=None,
        may_continue=None,
    ):
        fixture = self.fixture

        return confirm_batch(
            fixture.commits,
            fixture.record,
            scope=fixture.scope,
            verifier=verifier or (
                lambda workspace: (
                    True, "unittest_passed=1"
                )
            ),
            may_continue=may_continue or (
                lambda: True
            ),
        )

    def state(self):
        return self.fixture.binding()["state"]

    def test_commit(self):
        result = self.confirm()

        self.assertEqual(
            result["status"], "committed"
        )

        self.assertEqual(
            self.state(), "committed"
        )

    def test_task_not_completed(self):
        result = self.confirm()

        self.assertIs(
            result["task_completed"], False
        )

        with self.fixture.store.tx() as conn:
            row = conn.execute(
                "SELECT status,rotations,last_hash "
                "FROM tasks WHERE id=1"
            ).fetchone()

        self.assertEqual(row["status"], "running")
        self.assertEqual(row["rotations"], 1)

        self.assertEqual(
            row["last_hash"],
            self.fixture.after_digest,
        )

    def test_failed_verification(self):
        with self.assertRaises(ValueError):
            self.confirm(
                verifier=lambda workspace: (
                    False, "verification_failed"
                )
            )

        self.assertEqual(self.state(), "prepared")

    def test_wrong_test_count(self):
        with self.assertRaises(ValueError):
            self.confirm(
                verifier=lambda workspace: (
                    True, "unittest_passed=2"
                )
            )

        self.assertEqual(self.state(), "prepared")

    def test_partial_workspace_denied(self):
        fixture = self.fixture

        (fixture.work / fixture.b).write_text(
            "b = 1\n"
        )

        with self.assertRaises(ValueError):
            self.confirm()

        self.assertEqual(self.state(), "prepared")

    def test_operator_stop(self):
        with self.assertRaises(ValueError):
            self.confirm(
                may_continue=lambda: False
            )

        self.assertEqual(self.state(), "prepared")

    def test_paused_task_denied(self):
        with self.fixture.store.tx() as conn:
            conn.execute(
                "INSERT INTO settings VALUES "
                "('paused','1')"
            )

        with self.assertRaises(ValueError):
            self.confirm()

        self.assertEqual(self.state(), "prepared")

    def test_cancelled_task_denied(self):
        with self.fixture.store.tx() as conn:
            conn.execute(
                "UPDATE tasks SET desired='cancel'"
            )

        with self.assertRaises(ValueError):
            self.confirm()

        self.assertEqual(self.state(), "prepared")

    def test_closed_session_denied(self):
        with self.fixture.store.tx() as conn:
            conn.execute(
                "UPDATE sessions SET ended=100"
            )

        with self.assertRaises(ValueError):
            self.confirm()

        self.assertEqual(self.state(), "prepared")

    def test_duplicate_commit_denied(self):
        self.confirm()

        with self.assertRaises(ValueError):
            self.confirm()

        self.assertEqual(self.state(), "committed")

    def test_committed_recovery_preserves_source(self):
        self.confirm()

        result = self.fixture.recover()

        self.assertEqual(
            result["status"], "committed_preserved"
        )

        self.assertEqual(
            inventory(self.fixture.work),
            self.fixture.after,
        )

    def test_sqlite_failure_is_atomic(self):
        with patch.object(
            self.fixture.store,
            "event",
            side_effect=RuntimeError(
                "fixture_database_failure"
            ),
        ):
            with self.assertRaises(RuntimeError):
                self.confirm()

        self.assertEqual(self.state(), "prepared")

        with self.fixture.store.tx() as conn:
            task = conn.execute(
                "SELECT * FROM tasks WHERE id=1"
            ).fetchone()

            session = conn.execute(
                "SELECT * FROM sessions"
            ).fetchone()

            count = conn.execute(
                "SELECT COUNT(*) FROM checkpoints"
            ).fetchone()[0]

        self.assertEqual(
            task["last_hash"],
            self.fixture.before_digest,
        )

        self.assertEqual(task["rotations"], 0)
        self.assertIsNone(session["ended"])
        self.assertEqual(count, 0)
