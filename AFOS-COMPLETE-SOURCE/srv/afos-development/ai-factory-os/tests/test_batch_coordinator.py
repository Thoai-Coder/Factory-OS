import unittest

from unittest.mock import Mock

import test_batch_bridge as fixtures

from ai_factory.batch_coordinator import (
    BatchCoordinator,
    BatchHistory,
    batch_fingerprint,
    make_record,
)
from ai_factory.controller import worker_lock
from ai_factory.workspace import inventory


class BatchCoordinatorTests(unittest.TestCase):

    def setUp(self):
        fixture = fixtures.BatchBridgeTests(
            methodName="test_real_store_commit"
        )

        self.addCleanup(fixture.doCleanups)
        fixture.setUp()

        self.f = fixture
        self.history = BatchHistory(
            self.f.store
        )

    def reserve(self):
        return self.history.reserve(
            self.f.task,
            self.f.session,
            self.f.before_digest,
        )

    def fingerprint(self):
        return batch_fingerprint(
            self.f.before,
            self.f.after,
        )

    def test_fingerprint_stable(self):
        self.assertEqual(
            self.fingerprint(),
            self.fingerprint(),
        )

    def test_fingerprint_order_independent(self):
        self.assertEqual(
            self.fingerprint(),
            batch_fingerprint(
                dict(reversed(
                    list(self.f.before.items())
                )),
                dict(reversed(
                    list(self.f.after.items())
                )),
            ),
        )

    def test_fingerprint_no_change_denied(self):
        with self.assertRaises(ValueError):
            batch_fingerprint(
                self.f.before,
                self.f.before,
            )

    def test_fingerprint_file_removal_denied(self):
        after = dict(self.f.after)
        after.pop(next(iter(after)))

        with self.assertRaises(ValueError):
            batch_fingerprint(
                self.f.before,
                after,
            )

    def test_attempt_reservation(self):
        self.reserve()

        rows = self.f.store.read(
            "SELECT * FROM batch_attempts"
        )

        self.assertEqual(len(rows), 1)

    def test_session_reuse_denied(self):
        self.reserve()

        with self.assertRaisesRegex(
            ValueError,
            "batch_session_already_used",
        ):
            self.reserve()

    def test_attempt_checkpoint_mismatch(self):
        with self.assertRaises(ValueError):
            self.history.reserve(
                self.f.task,
                self.f.session,
                "f" * 64,
            )

    def test_attempt_unknown_session(self):
        with self.assertRaises(ValueError):
            self.history.reserve(
                self.f.task,
                "unknown-session",
                self.f.before_digest,
            )

    def test_attempt_fingerprint_binding(self):
        self.reserve()

        self.history.bind(
            self.f.task,
            self.f.session,
            self.f.before_digest,
            self.fingerprint(),
        )

        rows = self.f.store.read(
            "SELECT fingerprint FROM batch_attempts"
        )

        self.assertEqual(
            rows[0]["fingerprint"],
            self.fingerprint(),
        )

    def test_duplicate_fingerprint_denied(self):
        self.reserve()

        args = (
            self.f.task,
            self.f.session,
            self.f.before_digest,
            self.fingerprint(),
        )

        self.history.bind(*args)

        with self.assertRaisesRegex(
            ValueError,
            "batch_duplicate_patch",
        ):
            self.history.bind(*args)

    def test_record_matches_verified_fixture(self):
        result = make_record(
            self.f.work,
            task_id=self.f.task,
            project_id=self.f.project,
            session_id=self.f.session,
            expected_tests=self.f.record[
                "expected_tests"
            ],
            before=self.f.before,
            after=self.f.after,
        )

        self.assertEqual(
            result,
            self.f.record,
        )

    def test_record_workspace_mutation_denied(self):
        (self.f.work / self.f.a).write_text(
            "a = 999\n"
        )

        with self.assertRaises(ValueError):
            make_record(
                self.f.work,
                task_id=self.f.task,
                project_id=self.f.project,
                session_id=self.f.session,
                expected_tests=1,
                before=self.f.before,
                after=self.f.after,
            )

    def test_coordinator_export_denied(self):
        provider = Mock()

        coordinator = BatchCoordinator(
            self.f.store,
            provider,
            self.f.manager,
        )

        with self.assertRaisesRegex(
            ValueError,
            "source_export_denied",
        ):
            with worker_lock(self.f.store.root):
                coordinator.run(
                    task_id=self.f.task,
                    project_id=self.f.project,
                    session_id=self.f.session,
                    checkpoint=self.f.before_digest,
                    scope=self.f.scope,
                    locations={},
                    objective="repair",
                    expected_tests=1,
                )

        provider.send.assert_not_called()

    def test_history_does_not_change_workspace(self):
        self.reserve()

        self.history.bind(
            self.f.task,
            self.f.session,
            self.f.before_digest,
            self.fingerprint(),
        )

        self.assertEqual(
            inventory(self.f.work),
            self.f.before,
        )

        self.assertEqual(
            self.f.ledger(),
            [],
        )
