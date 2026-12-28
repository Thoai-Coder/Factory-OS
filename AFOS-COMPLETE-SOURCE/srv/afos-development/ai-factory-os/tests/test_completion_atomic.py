"""Offline evidence provenance, late rollback and restart tests."""

from dataclasses import replace
import json
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from ai_factory.completion_contract import TrustedVerification
from ai_factory.store import Store
from tests.completion_fixture import finalize_fixture, sign_fixture


class AtomicCompletionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        project = self.store.project("atomic", "fixture")
        self.task = self.store.submit(project, "atomic", "test", "work", 3)
        self.store.claim()
        self.session = self.store.new_session(self.task)
        self.report = sign_fixture(self.store, TrustedVerification(
            self.task, self.session, 1, "a"*64, "a"*64, "passed", "real",
            0, 3, 3, "unittest_passed=3", "independent_unittest_verifier",
        ))

    def assertBlocked(self, report):
        self.assertEqual(finalize_fixture(self.store, report), "UNKNOWN")
        self.assertEqual(self.store.task(self.task)["status"], "blocked")
        self.assertEqual(self.store.read("SELECT * FROM verification_receipts"), [])
        self.assertEqual(self.store.read("SELECT * FROM memories"), [])
        self.assertEqual(self.store.read("SELECT * FROM events WHERE kind='succeeded'"), [])

    def test_late_failure_rolls_back_every_write_and_restart_is_idempotent(self):
        original = self.store.event

        def fail_after_outbox(conn, task, kind, *args):
            original(conn, task, kind, *args)
            if kind == "succeeded":
                raise sqlite3.OperationalError("simulated disk failure")

        with patch.object(self.store, "event", side_effect=fail_after_outbox):
            with self.assertRaises(sqlite3.OperationalError):
                finalize_fixture(self.store, self.report)
        reopened = Store(self.store.root)
        for table in ("outbox", "checkpoints", "task_completions",
                      "verification_receipts", "memories"):
            self.assertEqual(reopened.read("SELECT * FROM " + table), [])
        self.assertIsNone(reopened.read("SELECT ended FROM sessions")[0]["ended"])
        self.assertEqual(reopened.task(self.task)["status"], "running")
        self.assertEqual(reopened.recover(), 1)
        self.assertEqual(reopened.completion(self.task)["status"], "INTERRUPTED")
        self.assertEqual(Store(self.store.root).recover(), 0)

    def test_restart_after_commit_does_not_repeat(self):
        self.assertEqual(finalize_fixture(self.store, self.report), "VERIFIED")
        reopened = Store(self.store.root)
        self.assertEqual(reopened.recover(), 0)
        self.assertIsNone(reopened.claim())
        self.assertEqual(len(reopened.read("SELECT * FROM verification_receipts")), 1)
        self.assertEqual(reopened.task(self.task)["rotations"], 1)

    def test_cancel_wins_even_with_valid_signature(self):
        self.store.control("cancel", self.task)
        self.assertEqual(finalize_fixture(self.store, self.report), "INTERRUPTED")
        self.assertEqual(self.store.task(self.task)["status"], "cancelled")
        self.assertEqual(self.store.read("SELECT * FROM verification_receipts"), [])

    def test_unsigned_public_constructor(self):
        self.assertBlocked(replace(self.report, signature=b""))

    def test_forged_counts_and_evidence(self):
        self.assertBlocked(replace(self.report, actual_tests=42, expected_tests=42,
                                   evidence="unittest_passed=42"))

    def test_policy_changed_after_verification(self):
        with self.store.tx() as conn:
            self.store.put(conn, f"test_acceptance:{self.task}",
                           json.dumps({"expected_tests": 3, "allowed_paths": []}))
        self.assertBlocked(self.report)

    def test_mutated_candidate(self):
        self.assertBlocked(replace(self.report, candidate_digest="c"*64, verification_digest="c"*64))

    def test_replay_with_new_session(self):
        self.store.session_end(self.task, self.session, "context_rotate", "", "")
        new = self.store.new_session(self.task)
        self.assertBlocked(replace(self.report, session_id=new))

    def test_parallel_or_superseded_session_is_denied(self):
        with self.assertRaisesRegex(ValueError, "session_already_active"):
            self.store.new_session(self.task)
        with self.store.tx() as conn:
            conn.execute("INSERT INTO sessions(id,task_id,attempt,started) VALUES(?,?,1,1)",
                         ("b"*32, self.task))
        with self.assertRaisesRegex(ValueError, "completion_stale"):
            finalize_fixture(self.store, self.report)

    def test_signature_from_wrong_key(self):
        sign_fixture(self.store, self.report)
        self.assertBlocked(self.report)

    def test_unavailable_authority(self):
        with self.store.tx() as conn:
            self.store.put(conn, "verification:ed25519", "")
        self.assertBlocked(self.report)
