import sqlite3
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from ai_factory.store import Store
from tests.completion_fixture import finalize_fixture, sign_fixture


LEGACY_SCHEMA = """
CREATE TABLE projects(
 id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL,
 goal TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
 next_research REAL NOT NULL DEFAULT 0
);
CREATE TABLE tasks(
 id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id),
 title TEXT NOT NULL, objective TEXT NOT NULL, kind TEXT NOT NULL,
 fingerprint TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued',
 desired TEXT NOT NULL DEFAULT '', attempts INTEGER NOT NULL DEFAULT 0,
 allowance INTEGER NOT NULL, rotations INTEGER NOT NULL DEFAULT 0,
 repairs INTEGER NOT NULL DEFAULT 0, stale INTEGER NOT NULL DEFAULT 0,
 created REAL NOT NULL, available REAL NOT NULL, started REAL,
 parent INTEGER REFERENCES tasks(id), last_hash TEXT NOT NULL DEFAULT '',
 reason TEXT NOT NULL DEFAULT ''
);
CREATE TABLE sessions(
 id TEXT PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES tasks(id),
 attempt INTEGER NOT NULL, started REAL NOT NULL, ended REAL, reason TEXT,
 digest TEXT
);
CREATE TABLE task_completions(
 id INTEGER PRIMARY KEY,
 task_id INTEGER NOT NULL REFERENCES tasks(id),
 session_id TEXT NOT NULL REFERENCES sessions(id),
 attempt INTEGER NOT NULL CHECK(attempt>=0),
 process_exit INTEGER,
 execution_status TEXT NOT NULL CHECK(execution_status IN ('completed','failed','interrupted','unknown')),
 verification_status TEXT NOT NULL CHECK(verification_status IN ('passed','failed','missing','stale','not_run')),
 status TEXT NOT NULL CHECK(status IN ('VERIFIED','FAILED','INTERRUPTED','UNKNOWN')),
 verifier TEXT NOT NULL DEFAULT '', evidence TEXT NOT NULL DEFAULT '',
 payload TEXT NOT NULL, recorded REAL NOT NULL,
 UNIQUE(task_id,session_id,attempt), UNIQUE(session_id)
);
CREATE INDEX task_completions_task ON task_completions(task_id, id DESC);
CREATE UNIQUE INDEX task_completions_unique_evidence ON task_completions(evidence);
CREATE INDEX "legacy evidence index" ON task_completions(status);
CREATE INDEX "weird "" quoted" ON task_completions(verifier);
"""


class CompletionMigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = self.tmp.name + "/state.sqlite3"
        with sqlite3.connect(self.db) as conn:
            conn.executescript(LEGACY_SCHEMA)
            conn.execute(
                "INSERT INTO projects(id,name,goal) VALUES(1,'legacy','goal')"
            )
            conn.execute(
                """INSERT INTO tasks(
                    id,project_id,title,objective,kind,fingerprint,allowance,
                    created,available
                ) VALUES(1,1,'task','objective','work','fingerprint',2,1,1)"""
            )
            conn.execute(
                "INSERT INTO sessions(id,task_id,attempt,started) VALUES('s1',1,1,1)"
            )
            conn.execute(
                """INSERT INTO task_completions(
                    id,task_id,session_id,attempt,process_exit,execution_status,
                    verification_status,status,verifier,evidence,payload,recorded
                ) VALUES(7,1,'s1',1,0,'completed','passed','UNKNOWN',
                         'legacy-label','legacy text','legacy-json',2)"""
            )

    def test_migration_preserves_records_indexes_and_is_idempotent(self):
        store = Store(self.tmp.name)
        row = store.read("SELECT * FROM task_completions WHERE id=7")[0]
        self.assertEqual(row["session_id"], "s1")
        self.assertEqual(row["evidence"], "legacy text")
        self.assertEqual(row["candidate_digest"], "")
        self.assertEqual(row["verification_mode"], "unknown")
        indexes = {
            entry["name"] for entry in store.read(
                "SELECT name FROM sqlite_master WHERE type='index' "
                "AND tbl_name='task_completions'"
            )
        }
        self.assertIn("task_completions_task", indexes)
        self.assertIn("task_completions_unique_evidence", indexes)
        self.assertIn("legacy evidence index", indexes)
        self.assertIn('weird " quoted', indexes)
        unique_indexes = {
            entry["name"] for entry in store.read(
                "PRAGMA index_list(task_completions)"
            ) if entry["unique"] == 1
        }
        self.assertIn("sqlite_autoindex_task_completions_1", unique_indexes)
        self.assertIn("sqlite_autoindex_task_completions_2", unique_indexes)
        self.assertIn("task_completions_unique_evidence", unique_indexes)
        Store(self.tmp.name)
        check = sqlite3.connect(self.db)
        try:
            self.assertEqual(check.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(check.execute("PRAGMA foreign_key_check").fetchall(), [])
        finally:
            check.close()

    def test_incoming_foreign_key_view_and_trigger_survive(self):
        with sqlite3.connect(self.db) as conn:
            conn.executescript("""
                CREATE TABLE links(completion INTEGER REFERENCES task_completions(id)
                                   ON DELETE CASCADE);
                INSERT INTO links VALUES(7);
                CREATE VIEW linked AS SELECT evidence FROM task_completions
                  JOIN links ON id=completion;
                CREATE TABLE audit(id INTEGER);
                CREATE TRIGGER completion_audit AFTER UPDATE ON task_completions
                  BEGIN INSERT INTO audit VALUES(NEW.id); END;
            """)
        store = Store(self.tmp.name)
        self.assertEqual(store.read("SELECT * FROM linked"), [{"evidence": "legacy text"}])
        with store.tx() as conn:
            self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            conn.execute("UPDATE task_completions SET evidence='changed' WHERE id=7")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("INSERT INTO links VALUES(99)")
        self.assertEqual(store.read("SELECT * FROM audit"), [{"id": 7}])

    def test_orphan_rolls_back_bootstrap_and_rebuild(self):
        with sqlite3.connect(self.db) as conn:
            conn.execute("UPDATE task_completions SET session_id='orphan'")
        with self.assertRaisesRegex(ValueError, "foreign_key_failed"):
            Store(self.tmp.name)
        with sqlite3.connect(self.db) as conn:
            self.assertFalse(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE name IN ('outbox','task_completions_v9')"
            ).fetchall())
            self.assertEqual(conn.execute("SELECT session_id FROM task_completions").fetchone()[0],
                             "orphan")

    def test_unknown_column_cannot_be_silently_discarded(self):
        with sqlite3.connect(self.db) as conn:
            conn.execute("ALTER TABLE task_completions ADD COLUMN extension TEXT DEFAULT 'kept'")
        with self.assertRaisesRegex(ValueError, "unknown_columns"):
            Store(self.tmp.name)
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT extension FROM task_completions").fetchone()[0],
                             "kept")

    def test_failed_index_recreation_rolls_back_legacy_table(self):
        original = Store._migrate_completion_schema

        def fail_after_migration(connection):
            original(connection)
            raise sqlite3.OperationalError("injected migration failure")

        with mock.patch.object(
            Store, "_migrate_completion_schema", side_effect=fail_after_migration
        ):
            with self.assertRaises(sqlite3.OperationalError):
                Store(self.tmp.name)

        conn = sqlite3.connect(self.db)
        try:
            columns = {
                row[1] for row in conn.execute(
                    "PRAGMA table_info(task_completions)"
                )
            }
            self.assertNotIn("candidate_digest", columns)
            self.assertEqual(
                conn.execute("SELECT evidence FROM task_completions WHERE id=7").fetchone()[0],
                "legacy text",
            )
            self.assertEqual(
                conn.execute("SELECT name FROM sqlite_master WHERE type='table' "
                             "AND name='task_completions_legacy'").fetchall(),
                [],
            )
        finally:
            conn.close()


    def test_failed_migration_keeps_quoted_indexes_on_rollback(self):
        original = Store._migrate_completion_schema

        def fail_after_migration(connection):
            original(connection)
            raise sqlite3.OperationalError("injected failure after index rebuild")

        with mock.patch.object(
            Store, "_migrate_completion_schema", side_effect=fail_after_migration
        ):
            with self.assertRaises(sqlite3.OperationalError):
                Store(self.tmp.name)

        conn = sqlite3.connect(self.db)
        try:
            indexes = {
                row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index' "
                    "AND tbl_name='task_completions'"
                )
            }
            self.assertIn("legacy evidence index", indexes)
            self.assertIn('weird " quoted', indexes)
            self.assertIn("task_completions_unique_evidence", indexes)
            self.assertEqual(
                conn.execute("SELECT evidence FROM task_completions WHERE id=7").fetchone()[0],
                "legacy text",
            )
        finally:
            conn.close()


class TrustedCompletionContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.project = self.store.project("trusted", "Trusted completion fixture")
        self.task = self.store.submit(
            self.project, "Trusted task", "Offline fixture", "work", 2
        )
        claimed = self.store.claim()
        self.attempt = claimed["attempts"]
        self.session = self.store.new_session(self.task)
        self.digest = "a" * 64

    def evidence(self, **changes):
        from ai_factory.completion_contract import issue_verification

        record = {
            "task_id": self.task,
            "session_id": self.session,
            "attempt": self.attempt,
            "candidate_digest": self.digest,
            "verification_digest": self.digest,
            "outcome": "passed",
            "mode": "real",
            "process_exit": 0,
            "expected_tests": 3,
            "actual_tests": 3,
            "evidence": "unittest_passed=3",
            "verifier_id": "independent_unittest_verifier",
        }
        record.update(changes)
        return issue_verification(**record)

    def record(self, trusted=None, digest=None):
        return self.store.record_completion(
            self.task,
            self.session,
            self.attempt,
            process_exit=0,
            execution_status="completed",
            verification_status="passed",
            evidence="unittest_passed=3",
            verifier="independent_unittest_verifier",
            candidate_digest=self.digest if trusted is not None else "",
            trusted_verification=trusted,
        )

    def test_independent_verifier_grants_verified(self):
        report = sign_fixture(self.store, self.evidence())
        self.assertEqual(finalize_fixture(self.store, report), "VERIFIED")
        self.assertEqual(self.store.task(self.task)["status"], "succeeded")
        row = self.store.completion(self.task)
        self.assertEqual(row["verification_mode"], "real")
        self.assertEqual(row["candidate_digest"], self.digest)
        self.assertEqual(row["expected_tests"], 3)
        self.assertEqual(row["actual_tests"], 3)

    def test_unsigned_public_object_has_no_authority(self):
        self.assertEqual(self.record(self.evidence()), "UNKNOWN")

    def test_signed_observation_outside_atomic_finalization_is_untrusted(self):
        self.assertEqual(self.record(sign_fixture(self.store, self.evidence())), "UNKNOWN")

    def test_self_declared_pass_remains_unknown(self):
        self.assertEqual(self.record(), "UNKNOWN")

    def test_plain_object_cannot_forge_verification(self):
        forged = SimpleNamespace(
            task_id=self.task,
            session_id=self.session,
            attempt=self.attempt,
            candidate_digest=self.digest,
            verification_digest=self.digest,
            outcome="passed",
            mode="real",
            process_exit=0,
            expected_tests=3,
            actual_tests=3,
            evidence="unittest_passed=3",
            verifier_id="independent_unittest_verifier",
        )
        with self.assertRaisesRegex(
            ValueError, "completion_verification_evidence_invalid"
        ):
            self.record(forged)

    def test_identity_and_digest_mismatch_rejected(self):
        for changes in (
            {"task_id": self.task + 1},
            {"session_id": "other-session"},
            {"attempt": self.attempt + 1},
            {"candidate_digest": "b" * 64},
            {"verification_digest": "b" * 64},
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    self.record(self.evidence(**changes))

    def test_exit_zero_without_test_count_not_verified(self):
        with self.assertRaisesRegex(
            ValueError, "completion_verification_outcome_mismatch"
        ):
            self.record(self.evidence(actual_tests=None))

    def test_interrupted_and_review_required_states(self):
        with self.store.tx() as c:
            c.execute("UPDATE tasks SET attempts=attempts+1 WHERE id=?", (self.task,))
        self.attempt += 1
        self.session = self.store.new_session(self.task)
        status = self.store.record_completion(
            self.task,
            self.session,
            self.attempt,
            process_exit=None,
            execution_status="interrupted",
            verification_status="not_run",
            evidence="controller_stop",
            verifier="independent_unittest_verifier",
            candidate_digest=self.digest,
            trusted_verification=self.evidence(
                outcome="interrupted",
                mode="real",
                process_exit=None,
                expected_tests=None,
                actual_tests=None,
                evidence="controller_stop",
            ),
        )
        self.assertEqual(status, "INTERRUPTED")

    def test_mock_pass_is_mock_not_verified(self):
        status = self.store.record_completion(
            self.task,
            self.session,
            self.attempt,
            process_exit=0,
            execution_status="completed",
            verification_status="passed",
            evidence="mock_fixture_unittest_passed=1",
            verifier="mock_fixture_verifier",
            candidate_digest=self.digest,
            trusted_verification=self.evidence(
                outcome="passed",
                mode="mock",
                process_exit=0,
                expected_tests=1,
                actual_tests=1,
                evidence="mock_fixture_unittest_passed=1",
                verifier_id="mock_fixture_verifier",
            ),
        )
        self.assertEqual(status, "MOCK")

    def test_review_required_does_not_grant_verified(self):
        status = self.store.record_completion(
            self.task,
            self.session,
            self.attempt,
            process_exit=None,
            execution_status="completed",
            verification_status="passed",
            evidence="research_report_exists",
            verifier="codex_research_existence_check",
            candidate_digest=self.digest,
            trusted_verification=self.evidence(
                outcome="review_required",
                mode="research",
                process_exit=None,
                expected_tests=None,
                actual_tests=None,
                evidence="research_report_exists",
                verifier_id="codex_research_existence_check",
            ),
        )
        self.assertEqual(status, "REVIEW_REQUIRED")

    def test_replay_and_stale_attempt_rejected(self):
        report = sign_fixture(self.store, self.evidence())
        self.assertEqual(finalize_fixture(self.store, report), "VERIFIED")
        self.assertEqual(self.store.task(self.task)["status"], "succeeded")
        with self.assertRaisesRegex(ValueError, "completion_stale"):
            self.record(report)
        with self.store.tx() as c:
            c.execute("UPDATE tasks SET attempts=attempts+1 WHERE id=?", (self.task,))
        with self.assertRaisesRegex(ValueError, "completion_stale_attempt"):
            self.record(self.evidence())

    def test_restart_preserves_verified_record(self):
        report = sign_fixture(self.store, self.evidence())
        self.assertEqual(finalize_fixture(self.store, report), "VERIFIED")
        self.assertEqual(self.store.task(self.task)["status"], "succeeded")
        reopened = Store(self.tmp.name)
        row = reopened.completion(self.task)
        self.assertEqual(row["status"], "VERIFIED")
        self.assertEqual(row["session_id"], self.session)


if __name__ == "__main__":
    unittest.main()
