import copy
import sqlite3
import tempfile
import unittest

from contextlib import contextmanager
from pathlib import Path

from ai_factory.batch_commit import BatchCommit
from ai_factory.patch_scope import build_repair_scope
from ai_factory.patch_promotion import digest_inventory
from ai_factory.workspace import Workspace, inventory


class FixtureStore:

    def __init__(self, root):
        self.root = root
        self.db = root / "fixture.sqlite3"

        with self.tx() as conn:
            conn.executescript("""
                CREATE TABLE projects (
                    id INTEGER PRIMARY KEY
                );

                CREATE TABLE tasks (
                    id INTEGER PRIMARY KEY,
                    project_id INTEGER,
                    status TEXT,
                    desired TEXT,
                    last_hash TEXT
                );

                CREATE TABLE sessions (
                    id TEXT PRIMARY KEY,
                    task_id INTEGER,
                    ended REAL,
                    reason TEXT,
                    digest TEXT
                );

                CREATE TABLE protected_tests (
                    project_id INTEGER,
                    path TEXT,
                    digest TEXT
                );

                CREATE TABLE checkpoints (
                    task_id INTEGER,
                    session_id TEXT,
                    digest TEXT,
                    evidence TEXT
                );

                CREATE TABLE settings (
                    key TEXT PRIMARY KEY,
                    value TEXT
                );

                CREATE TABLE events (
                    task_id INTEGER,
                    name TEXT,
                    detail TEXT
                );
            """)

    @contextmanager
    def tx(self):
        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")

        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def clock(self):
        return 100.0

    def value(self, conn, key):
        row = conn.execute(
            "SELECT value FROM settings WHERE key=?",
            (key,),
        ).fetchone()

        return row[0] if row else None

    def event(self, conn, task_id, name, detail):
        conn.execute(
            "INSERT INTO events VALUES (?,?,?)",
            (task_id, name, detail),
        )


class BatchCommitTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name)
        self.manager = Workspace(self.root)
        self.store = FixtureStore(self.root)

        self.work = self.manager.path(1)

        (self.work / "src").mkdir()
        (self.work / "tests").mkdir()

        self.a = "src/a.py"
        self.b = "src/b.py"
        self.test = "tests/test_original.py"

        (self.work / self.a).write_text("a = 1\n")
        (self.work / self.b).write_text("b = 1\n")
        (self.work / self.test).write_text("assert True\n")

        self.before = inventory(self.work)
        self.before_digest = self.manager.checkpoint(1)

        self.scope = build_repair_scope(
            trusted_baseline=self.before,
            current_inventory=self.before,
            protected_tests={
                self.test: self.before[self.test]
            },
            allowed_paths={self.a, self.b},
        )

        self.apply(self.a, self.b)

        self.after = inventory(self.work)
        self.after_digest = self.manager.checkpoint(1)

        (self.work / self.a).write_text("a = 1\n")
        (self.work / self.b).write_text("b = 1\n")

        self.record = {
            "version": 1,
            "task_id": 1,
            "project_id": 1,
            "session_id": "fixture-session",
            "before": self.before_digest,
            "after": self.after_digest,
            "expected_tests": 1,
            "files": [
                {
                    "path": path,
                    "old_sha256": self.before[path],
                    "new_sha256": self.after[path],
                    "mode": 0o600,
                }
                for path in (self.a, self.b)
            ],
        }

        with self.store.tx() as conn:
            conn.execute(
                "INSERT INTO projects VALUES (1)"
            )

            conn.execute(
                "INSERT INTO tasks VALUES "
                "(1,1,'running','',?)",
                (self.before_digest,),
            )

            conn.execute(
                "INSERT INTO sessions VALUES "
                "('fixture-session',1,NULL,NULL,NULL)"
            )

            conn.execute(
                "INSERT INTO protected_tests VALUES (1,?,?)",
                (self.test, self.before[self.test]),
            )

        self.commits = BatchCommit(
            self.store, self.manager
        )

    def apply(self, *paths):
        for path in paths:
            name = Path(path).stem

            (self.work / path).write_text(
                name + " = 2\n"
            )

    def prepare(self):
        return self.commits.prepare(
            self.record, scope=self.scope
        )

    def binding(self, record=None, scope=None):
        return self.commits.binding(
            self.record if record is None else record,
            scope=self.scope if scope is None else scope,
        )

    def recover(self):
        return self.commits.recover(
            self.record, scope=self.scope
        )

    def test_prepare(self):
        self.assertEqual(
            self.prepare(), "prepared"
        )

        self.assertEqual(
            self.binding()["state"], "prepared"
        )

    def test_duplicate_prepare_denied(self):
        self.prepare()

        with self.assertRaises(ValueError):
            self.prepare()

    def test_closed_session_denied(self):
        with self.store.tx() as conn:
            conn.execute(
                "UPDATE sessions SET ended=100"
            )

        with self.assertRaises(ValueError):
            self.prepare()

    def test_paused_denied(self):
        with self.store.tx() as conn:
            conn.execute(
                "INSERT INTO settings VALUES "
                "('paused','1')"
            )

        with self.assertRaises(ValueError):
            self.prepare()

    def test_wrong_checkpoint_denied(self):
        with self.store.tx() as conn:
            conn.execute(
                "UPDATE tasks SET last_hash=?",
                ("f" * 64,),
            )

        with self.assertRaises(ValueError):
            self.prepare()

    def test_workspace_changed_denied(self):
        self.apply(self.a)

        with self.assertRaises(ValueError):
            self.prepare()

    def test_tampered_record_denied(self):
        self.prepare()

        record = copy.deepcopy(self.record)
        record["expected_tests"] = 2

        with self.assertRaises(ValueError):
            self.binding(record=record)

    def test_tampered_scope_denied(self):
        self.prepare()

        scope = copy.deepcopy(self.scope)

        scope["protected_tests"] = {}

        with self.assertRaises(ValueError):
            self.binding(scope=scope)

    def test_partial_rollback_updates_sqlite(self):
        self.prepare()
        self.apply(self.a)

        self.recover()

        self.assertEqual(
            inventory(self.work), self.before
        )

        self.assertEqual(
            self.binding()["state"], "rolled_back"
        )

    def test_full_rollback_updates_sqlite(self):
        self.prepare()
        self.apply(self.a, self.b)

        self.recover()

        self.assertEqual(
            inventory(self.work), self.before
        )

        self.assertEqual(
            self.binding()["state"], "rolled_back"
        )

    def test_recovery_idempotent(self):
        self.prepare()
        self.apply(self.a)

        self.recover()

        self.assertEqual(
            self.recover()["status"],
            "original_preserved",
        )

    def test_unbound_recovery_denied(self):
        self.apply(self.a)

        current = inventory(self.work)

        with self.assertRaises(ValueError):
            self.recover()

        self.assertEqual(
            inventory(self.work), current
        )
