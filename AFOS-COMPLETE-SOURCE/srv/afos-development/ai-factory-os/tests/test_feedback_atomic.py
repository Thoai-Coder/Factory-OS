import unittest

from unittest.mock import patch

import test_feedback_store
from ai_factory.feedback_store import (
    load_feedback,
    normalize_report,
)


class AtomicFeedbackTests(unittest.TestCase):

    def setUp(self):
        fixture = test_feedback_store.FeedbackStoreTests("test_save_and_load")
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()

        self.store = fixture.store
        self.task = fixture.task
        self.digest = fixture.digest
        self.report = fixture.report
        self.session = self.store.new_session(self.task)

        self.assertIsNotNone(self.session)

    def finish(self, feedback=None):
        return self.store.session_end(
            self.task,
            self.session,
            "verification_failed",
            self.digest,
            "verification_failed",
            feedback=feedback,
        )

    def load(self):
        return load_feedback(
            self.store,
            self.task,
            self.digest,
        )

    def test_atomic_feedback_saved(self):
        self.finish(self.report)

        self.assertEqual(
            self.load(),
            normalize_report(self.report),
        )

    def test_invalid_feedback_rolls_back(self):
        before = self.store.task(self.task)

        with self.assertRaises(ValueError):
            self.finish({"version": 999})

        self.assertEqual(
            self.store.task(self.task),
            before,
        )

        rows = self.store.read(
            "SELECT ended FROM sessions WHERE id=?",
            (self.session,),
        )

        self.assertIsNone(rows[0]["ended"])
        self.assertIsNone(self.load())

    def test_storage_failure_rolls_back(self):
        before = self.store.task(self.task)

        with patch(
            "ai_factory.feedback_store.save_feedback",
            side_effect=RuntimeError("offline fixture"),
        ):
            with self.assertRaises(RuntimeError):
                self.finish(self.report)

        self.assertEqual(
            self.store.task(self.task),
            before,
        )

        self.assertIsNone(self.load())

    def test_next_session_clears_old_feedback(self):
        self.finish(self.report)
        self.assertIsNotNone(self.load())

        self.session = self.store.new_session(self.task)
        self.assertIsNotNone(self.session)

        self.finish()

        self.assertIsNone(self.load())

    def test_interruption_preserves_same_checkpoint_feedback(self):
        self.finish(self.report)
        previous = self.load()
        self.assertIsNotNone(previous)

        session = self.store.new_session(self.task)
        self.assertIsNotNone(session)

        self.store.session_end(
            self.task,
            session,
            "context_rotate",
            self.digest,
            "",
        )

        self.assertEqual(self.load(), previous)

    def test_changed_checkpoint_clears_feedback(self):
        self.finish(self.report)
        self.assertIsNotNone(self.load())

        session = self.store.new_session(self.task)
        changed = (
            "c" * 64
            if self.digest != "c" * 64
            else "d" * 64
        )

        self.store.session_end(
            self.task,
            session,
            "context_rotate",
            changed,
            "",
        )

        self.assertIsNone(
            load_feedback(self.store, self.task, changed)
        )

    def test_controller_recovery_preserves_feedback(self):
        self.finish(self.report)
        previous = self.load()
        self.assertIsNotNone(previous)

        before = self.store.task(self.task)

        session = self.store.new_session(self.task)
        self.assertIsNotNone(session)

        from ai_factory.store import Store

        reopened = Store(self.store.root)

        self.assertEqual(reopened.recover(), 1)

        after = reopened.task(self.task)

        self.assertEqual(after["id"], before["id"])
        self.assertEqual(after["attempts"], before["attempts"])
        self.assertEqual(after["last_hash"], before["last_hash"])

        self.assertEqual(
            load_feedback(
                reopened,
                self.task,
                self.digest
            ),
            previous
        )

        rows = reopened.read(
            "SELECT reason FROM sessions WHERE id=?",
            (session,)
        )

        self.assertEqual(
            rows[0]["reason"],
            "controller_crash"
        )

    def test_context_rotation_persists_feedback(self):
        self.store.session_end(
            self.task,
            self.session,
            "context_rotate",
            self.digest,
            "verification_failed",
            feedback=self.report,
        )

        self.assertEqual(
            self.load(),
            normalize_report(self.report),
        )
