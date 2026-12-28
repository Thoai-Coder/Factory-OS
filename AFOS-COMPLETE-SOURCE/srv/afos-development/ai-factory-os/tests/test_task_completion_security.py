import json
import tempfile
import unittest
from unittest.mock import patch

from ai_factory.store import Store


class CompletionSecurityTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.store = Store(self.tmp.name)
        self.project = self.store.project(
            "completion-security",
            "Offline completion security fixture",
        )
        self.task = self.store.submit(
            self.project,
            "Completion test",
            "Offline fixture",
            "work",
            3,
        )
        claimed = self.store.claim()
        self.assertEqual(claimed["id"], self.task)
        self.attempt = claimed["attempts"]
        self.session = self.store.new_session(self.task)
        self.assertIsNotNone(self.session)

    def record(self, **changes):
        record = {
            "process_exit": 0,
            "execution_status": "completed",
            "verification_status": "passed",
            "evidence": "unittest_passed=1",
            "verifier": "independent_patch_verifier",
        }
        record.update(changes)
        return record

    def save(self, **changes):
        return self.store.record_completion(
            self.task,
            self.session,
            self.attempt,
            **self.record(**changes),
        )

    def test_exit_zero_is_not_verified(self):
        self.assertEqual(
            self.save(
                verification_status="missing",
                evidence="",
            ),
            "UNKNOWN",
        )

    def test_forged_verifier_label_is_not_verified(self):
        self.assertEqual(self.save(), "UNKNOWN")

    def test_missing_evidence_rejected(self):
        with self.assertRaisesRegex(
            ValueError,
            "completion_missing_verification_evidence",
        ):
            self.save(evidence="")
        self.assertIsNone(self.store.completion(self.task))

    def test_wrong_task_rejected(self):
        other = self.store.submit(
            self.project,
            "Other task",
            "Separate fixture",
            "work",
            3,
        )
        with self.assertRaisesRegex(
            ValueError,
            "completion_task_session_mismatch",
        ):
            self.store.record_completion(
                other,
                self.session,
                self.attempt,
                **self.record(),
            )

    def test_unknown_session_rejected(self):
        with self.assertRaisesRegex(
            ValueError,
            "completion_session_not_found",
        ):
            self.store.record_completion(
                self.task,
                "nonexistent-session",
                self.attempt,
                **self.record(),
            )

    def test_wrong_attempt_rejected(self):
        with self.assertRaisesRegex(
            ValueError,
            "completion_attempt_mismatch",
        ):
            self.store.record_completion(
                self.task,
                self.session,
                self.attempt + 1,
                **self.record(),
            )

    def test_stale_attempt_rejected(self):
        with self.store.tx() as c:
            c.execute(
                "UPDATE tasks SET attempts=attempts+1 WHERE id=?",
                (self.task,),
            )
        with self.assertRaisesRegex(
            ValueError,
            "completion_stale_attempt",
        ):
            self.save()

    def test_attempt_zero_cannot_verify(self):
        with self.store.tx() as c:
            c.execute(
                "UPDATE tasks SET attempts=0 WHERE id=?",
                (self.task,),
            )
            c.execute(
                "UPDATE sessions SET attempt=0 WHERE id=?",
                (self.session,),
            )
        self.attempt = 0
        self.assertEqual(self.save(), "UNKNOWN")

    def test_forged_payload_rejected(self):
        with self.assertRaisesRegex(
            ValueError,
            "completion_payload_mismatch",
        ):
            self.save(payload=json.dumps({
                "status": "VERIFIED",
            }))
        self.assertIsNone(self.store.completion(self.task))

    def test_duplicate_completion_rejected(self):
        self.save()
        with self.assertRaisesRegex(
            ValueError,
            "completion_duplicate",
        ):
            self.save()

    def test_nonzero_exit_failed(self):
        self.assertEqual(
            self.save(process_exit=1),
            "FAILED",
        )

    def test_interrupted_cannot_verify(self):
        self.assertEqual(
            self.save(
                execution_status="interrupted",
                process_exit=None,
            ),
            "INTERRUPTED",
        )

    def test_closed_session_bypass_rejected(self):
        self.store.session_end(
            self.task,
            self.session,
            "context_rotate",
            "",
            "",
        )
        with self.assertRaisesRegex(
            ValueError,
            "completion_internal_option_denied",
        ):
            self.save(allow_closed=True)

        with self.assertRaisesRegex(
            ValueError,
            "completion_stale",
        ):
            self.save()

    def test_transaction_rollback(self):
        with patch.object(
            self.store,
            "event",
            side_effect=RuntimeError("offline fixture"),
        ):
            with self.assertRaises(RuntimeError):
                self.save()

        self.assertIsNone(self.store.completion(self.task))

    def test_completion_survives_restart(self):
        self.save()
        reopened = Store(self.tmp.name)
        row = reopened.completion(self.task)
        self.assertEqual(row["status"], "UNKNOWN")
        self.assertEqual(row["session_id"], self.session)
        self.assertEqual(row["attempt"], self.attempt)

    def test_crash_recovery_records_interruption(self):
        reopened = Store(self.tmp.name)
        self.assertEqual(reopened.recover(), 1)
        row = reopened.completion(self.task)
        self.assertEqual(row["status"], "INTERRUPTED")
        self.assertEqual(row["session_id"], self.session)
        self.assertIsNone(row["process_exit"])


if __name__ == "__main__":
    unittest.main()
