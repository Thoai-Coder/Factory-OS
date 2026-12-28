import json
import tempfile
import unittest

from ai_factory.store import Store
from ai_factory.feedback_store import (
    feedback_key,
    normalize_report,
    save_feedback,
    load_feedback,
    clear_feedback,
)


class FeedbackStoreTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.store = Store(self.tmp.name)

        self.project = self.store.project(
            "feedback", "Offline persistence fixture"
        )

        self.task = self.store.submit(
            self.project,
            "Feedback test",
            "Offline fixture",
            "work",
            3
        )

        self.digest = "a" * 64
        self.session = "offline-feedback-session"

        self.report = {
            "version": 1,
            "category": "assertion",
            "tests_run": 3,
            "expected_tests": 3,
            "failures": [{
                "kind": "FAIL",
                "category": "assertion",
                "exception": "AssertionError",
                "test": "test_value",
                "file": "tests/test_value.py",
                "message": "PRIVATE_FIXTURE_SECRET"
            }],
            "fingerprint": "b" * 64
        }

        with self.store.tx() as c:
            c.execute(
                "UPDATE tasks SET status='running', "
                "last_hash=? WHERE id=?",
                (self.digest, self.task)
            )

        self.session = self.store.new_session(self.task)

        self.assertIsNotNone(self.session)

        self.store.session_end(
            self.task,
            self.session,
            "verification_failed",
            self.digest,
            "verification_failed"
        )

    def save(self):
        with self.store.tx() as c:
            save_feedback(
                self.store,
                c,
                self.task,
                self.session,
                self.digest,
                self.report
            )

    def load(self):
        return load_feedback(
            self.store,
            self.task,
            self.digest
        )

    def test_save_and_load(self):
        self.save()

        self.assertEqual(
            self.load(),
            normalize_report(self.report)
        )

    def test_survives_store_restart(self):
        self.save()

        reopened = Store(self.tmp.name)

        self.assertEqual(
            load_feedback(
                reopened,
                self.task,
                self.digest
            ),
            normalize_report(self.report)
        )

    def test_wrong_checkpoint_rejected(self):
        self.save()

        self.assertIsNone(
            load_feedback(
                self.store,
                self.task,
                "c" * 64
            )
        )

    def test_changed_task_checkpoint_rejected(self):
        self.save()

        with self.store.tx() as c:
            c.execute(
                "UPDATE tasks SET last_hash=? WHERE id=?",
                ("c" * 64, self.task)
            )

        self.assertIsNone(self.load())

    def test_wrong_session_rejected(self):
        with self.assertRaises(ValueError):
            with self.store.tx() as c:
                save_feedback(
                    self.store,
                    c,
                    self.task,
                    "nonexistent-session",
                    self.digest,
                    self.report
                )

        self.assertIsNone(self.load())

    def test_cross_task_isolation(self):
        self.save()

        other = self.store.submit(
            self.project,
            "Other task",
            "Separate fixture",
            "work",
            3
        )

        with self.store.tx() as c:
            c.execute(
                "UPDATE tasks SET last_hash=? WHERE id=?",
                (self.digest, other)
            )

            self.store.put(
                c,
                feedback_key(other),
                self.store.value(
                    c, feedback_key(self.task)
                )
            )

        self.assertIsNone(
            load_feedback(
                self.store,
                other,
                self.digest
            )
        )

        self.assertIsNotNone(self.load())

    def test_raw_sensitive_metadata_not_persisted(self):
        self.save()

        raw = self.store.setting(
            feedback_key(self.task)
        )

        self.assertNotIn("PRIVATE_FIXTURE_SECRET", raw)
        self.assertNotIn("tests/test_value.py", raw)
        self.assertNotIn("test_value", raw)
        self.assertNotIn("AssertionError", raw)

        self.assertIn("assertion", raw)

    def test_transaction_rollback(self):
        with self.assertRaises(RuntimeError):
            with self.store.tx() as c:
                save_feedback(
                    self.store,
                    c,
                    self.task,
                    self.session,
                    self.digest,
                    self.report
                )

                raise RuntimeError("offline rollback")

        self.assertIsNone(self.load())

    def test_malformed_record_rejected(self):
        with self.store.tx() as c:
            self.store.put(
                c,
                feedback_key(self.task),
                "{invalid-json"
            )

        self.assertIsNone(self.load())

    def test_clear_feedback(self):
        self.save()

        with self.store.tx() as c:
            clear_feedback(c, self.task)

        self.assertIsNone(self.load())


if __name__ == "__main__":
    unittest.main()
