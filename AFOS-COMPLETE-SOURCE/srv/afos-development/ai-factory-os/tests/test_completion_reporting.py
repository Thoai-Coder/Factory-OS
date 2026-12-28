import json
import tempfile
import unittest

from ai_factory.completion_reporting import format_event, task_report
from ai_factory.safe_notification import safe_notification
from ai_factory.store import Store
from ai_factory.telegram_commands import read_command


class CompletionReportingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.project = self.store.project("reporting", "Reporting fixture")
        self.task = self.store.submit(
            self.project, "Report task", "Offline fixture", "work", 2
        )
        self.claimed = self.store.claim()
        self.session = self.store.new_session(self.task)

    def test_completion_event_reports_durable_identities(self):
        from ai_factory.completion_contract import issue_verification

        digest = "a" * 64
        trusted = issue_verification(
            task_id=self.task,
            session_id=self.session,
            attempt=self.claimed["attempts"],
            candidate_digest=digest,
            verification_digest=digest,
            outcome="passed",
            mode="real",
            process_exit=0,
            expected_tests=3,
            actual_tests=3,
            evidence="unittest_passed=3",
            verifier_id="independent_unittest_verifier",
        )
        from tests.completion_fixture import finalize_fixture, sign_fixture
        self.assertEqual(finalize_fixture(self.store, sign_fixture(self.store, trusted)),
                         "VERIFIED")
        rows = self.store.read(
            "SELECT e.id AS event_id, e.task_id, e.kind, e.message " "FROM events e JOIN outbox o ON o.event_id=e.id "
            "WHERE e.task_id=? AND e.kind='task_completion_verified' ORDER BY e.id DESC LIMIT 1",
            (self.task,),
        )
        row = dict(rows[0]) if not isinstance(rows[0], dict) else rows[0]
        self.assertNotIn("verification PASS", safe_notification(row))
        text = safe_notification(row, store=self.store)
        self.assertIn(f"Nhiệm vụ #{self.task}", text)
        self.assertIn(f"session {self.session}", text)
        self.assertIn(f"attempt {self.claimed['attempts']}", text)
        self.assertIn("execution COMPLETED", text)
        self.assertIn("verification PASS", text)
        self.assertIn("mode REAL", text)
        self.assertIn("evidence unittest_passed=3", text)

        with self.store.tx() as c:
            pages = read_command(self.store, c, "/task", self.task)
        self.assertIn(f"session {self.session}", pages[-1])
        self.assertIn("verification PASS", pages[-1])
        self.assertIn(task_report(self.store, self.task), pages[-1])
        with self.store.tx() as c:
            c.execute("UPDATE verification_receipts SET signature=zeroblob(64)")
        self.assertIsNone(task_report(self.store, self.task))
        self.assertNotIn("verification PASS", safe_notification(row, store=self.store))

    def test_mock_and_unknown_are_distinguished(self):
        self.store.record_completion(
            self.task,
            self.session,
            self.claimed["attempts"],
            process_exit=0,
            execution_status="completed",
            verification_status="missing",
            evidence="mock fixture",
            verifier="mock_runner",
        )
        rows = self.store.read(
            "SELECT id AS event_id, task_id, kind, message FROM events " "WHERE task_id=? ORDER BY id DESC LIMIT 1",
            (self.task,),
        )
        row = dict(rows[0]) if not isinstance(rows[0], dict) else rows[0]
        text = safe_notification(row)
        self.assertIn("verification NOT_RUN", text)
        self.assertIn("mode UNKNOWN", text)
        self.assertIn("verification NOT_RUN", task_report(self.store, self.task))

    def test_mock_completion_never_reports_pass(self):
        from ai_factory.completion_contract import issue_verification
        from tests.completion_fixture import finalize_fixture

        report = issue_verification(
            task_id=self.task, session_id=self.session, attempt=self.claimed["attempts"],
            candidate_digest="a"*64, verification_digest="a"*64,
            outcome="passed", mode="mock", process_exit=0, expected_tests=1,
            actual_tests=1, evidence="mock_fixture_unittest_passed=1",
            verifier_id="mock_fixture_verifier",
        )
        self.assertEqual(finalize_fixture(self.store, report), "MOCK")
        text = task_report(self.store, self.task)
        self.assertIn("verification MOCK | mode MOCK", text)
        self.assertNotIn("verification PASS", text)
        self.assertEqual(self.store.task(self.task)["status"], "blocked")

    def test_evidence_count_is_canonical_and_bounded(self):
        from ai_factory.completion_reporting import bounded_evidence
        for count in ("1", "1821", "100000"):
            code = "unittest_passed=" + count
            self.assertEqual(bounded_evidence("VERIFIED", code), code)
            self.assertEqual(bounded_evidence("MOCK", code), "")
        for count in ("0", "01", "+3", "100001", "3\n", "３", "3 PRIVATE"):
            self.assertEqual(bounded_evidence("VERIFIED", "unittest_passed=" + count), "")

    def test_failure_event_does_not_store_raw_diagnostics(self):
        self.store.record_completion(
            self.task, self.session, self.claimed["attempts"], process_exit=1,
            execution_status="completed", verification_status="failed",
            evidence="verification_failed PRIVATE", verifier="runner",
        )
        row = self.store.read("SELECT id AS event_id,* FROM events ORDER BY id DESC LIMIT 1")[0]
        self.assertNotIn("PRIVATE", row["message"])
        self.assertIn("verification FAIL", safe_notification(row))
        self.assertNotIn("PRIVATE", task_report(self.store, self.task))

    def test_forged_or_inconsistent_event_cannot_report_pass(self):
        fields = dict(task_id=self.task, session_id=self.session, attempt=1,
                      execution_status="completed", verification_status="passed",
                      status="VERIFIED", verification_mode="real", evidence="unittest_passed=3")
        for changes in ({}, {"session_id": "X"*32}, {"task_id": self.task+1},
                        {"verification_mode": "mock"}, {"attempt": True}, {"status": []},
                        {"verification_status": {}}, {"evidence": "unittest_passed=3 SECRET"}):
            row = dict(event_id=1, task_id=self.task, kind="task_completion_verified",
                       message=json.dumps({**fields, **changes}))
            self.assertIsNone(format_event(row, store=self.store))
            self.assertNotIn("PASS", safe_notification(row, store=self.store))
        row.update(kind="task_completion_mock", message=json.dumps(fields))
        self.assertIsNone(format_event(row, store=self.store))

    def test_untrusted_evidence_is_filtered(self):
        row = {
            "event_id": 1,
            "task_id": self.task,
            "kind": "task_completion_unknown",
            "message": json.dumps({
                "session_id": self.session,
                "attempt": 1,
                "execution_status": "completed",
                "verification_status": "missing",
                "status": "UNKNOWN",
                "verification_mode": "mock",
                "evidence": "SECRET_TOKEN injected",
            }),
        }
        text = safe_notification(row)
        self.assertNotIn("SECRET_TOKEN", text)
        self.assertIn("mode MOCK", text)
        self.assertIn("verification NOT_RUN", text)
        self.assertIsNone(format_event({"task_id": self.task, "message": "bad"}))


if __name__ == "__main__":
    unittest.main()
