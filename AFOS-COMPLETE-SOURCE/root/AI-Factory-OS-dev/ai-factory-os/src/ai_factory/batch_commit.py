"""Task-bound SQLite metadata for multi-file repairs.

All operations require the exclusive controller lock.
This module does not authorize promotion or task completion.
"""

import hashlib
import json
import os

from .batch_journal import validate_record
from .batch_restore import restore_batch
from .patch_promotion import digest_inventory
from .patch_scope import (
    build_repair_scope,
    validate_repair_inventory,
)
from .workspace import inventory


def canonical(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def record_digest(record):
    validate_record(record)

    return hashlib.sha256(
        canonical(record).encode("utf-8")
    ).hexdigest()


def scope_digest(scope):
    trusted = build_repair_scope(
        trusted_baseline=scope["trusted_baseline"],
        current_inventory=scope["current_inventory"],
        protected_tests=scope["protected_tests"],
        allowed_paths=scope["editable_paths"],
        authorized_new_tests=scope["editable_new_tests"],
    )

    payload = {
        "trusted_baseline": trusted["trusted_baseline"],
        "current_inventory": trusted["current_inventory"],
        "protected_tests": trusted["protected_tests"],
        "editable_paths": sorted(trusted["editable_paths"]),
        "editable_new_tests": sorted(
            trusted["editable_new_tests"]
        ),
    }

    return hashlib.sha256(
        canonical(payload).encode("utf-8")
    ).hexdigest()


class BatchCommit:

    def __init__(self, store, manager):
        if os.geteuid() == 0:
            raise ValueError("root_execution_denied")

        self.store = store
        self.manager = manager

    @staticmethod
    def initialize(conn):
        conn.execute("""
            CREATE TABLE IF NOT EXISTS batch_commits (
                session_id TEXT PRIMARY KEY,
                task_id INTEGER NOT NULL,
                project_id INTEGER NOT NULL,
                before_digest TEXT NOT NULL,
                after_digest TEXT NOT NULL,
                record_digest TEXT NOT NULL,
                scope_digest TEXT NOT NULL,
                expected_tests INTEGER NOT NULL,
                state TEXT NOT NULL CHECK (
                    state IN (
                        'prepared',
                        'committed',
                        'rolled_back'
                    )
                ),
                created REAL NOT NULL,
                finished REAL,
                FOREIGN KEY(task_id)
                    REFERENCES tasks(id),
                FOREIGN KEY(project_id)
                    REFERENCES projects(id),
                FOREIGN KEY(session_id)
                    REFERENCES sessions(id)
            )
        """)

        conn.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS
                batch_one_pending_project
            ON batch_commits(project_id)
            WHERE state='prepared'
        """)

    def snapshot(self, digest):
        path = self.manager.snapshots / digest

        if path.is_symlink() or not path.is_dir():
            raise ValueError("batch_snapshot_missing")

        content = inventory(path)

        if digest_inventory(content) != digest:
            raise ValueError("batch_snapshot_corrupt")

        return content

    def validate_scope(self, record, scope):
        validate_record(record)

        scope_digest(scope)

        before = self.snapshot(record["before"])

        if before != scope["current_inventory"]:
            raise ValueError("batch_scope_mismatch")

        after = dict(before)

        for item in record["files"]:
            path = item["path"]

            if before.get(path) != item["old_sha256"]:
                raise ValueError("batch_file_hash_mismatch")

            after[path] = item["new_sha256"]

        changed = validate_repair_inventory(
            scope, after
        )

        if changed != {
            item["path"] for item in record["files"]
        }:
            raise ValueError("batch_file_scope_mismatch")

        if digest_inventory(after) != record["after"]:
            raise ValueError("batch_after_digest_mismatch")

        return before, after

    def prepare(self, record, *, scope):
        before, after = self.validate_scope(
            record, scope
        )

        task_id = record["task_id"]
        project_id = record["project_id"]
        session_id = record["session_id"]

        if inventory(self.manager.path(project_id)) != before:
            raise ValueError("batch_workspace_changed")

        with self.store.tx() as conn:
            self.initialize(conn)

            task = conn.execute(
                "SELECT * FROM tasks WHERE id=?",
                (task_id,),
            ).fetchone()

            if (
                not task
                or task["project_id"] != project_id
                or task["status"] != "running"
                or task["desired"]
                or task["last_hash"] != record["before"]
                or self.store.value(conn, "paused") == "1"
            ):
                raise ValueError("batch_task_not_eligible")

            session = conn.execute(
                "SELECT id FROM sessions "
                "WHERE id=? AND task_id=? "
                "AND ended IS NULL",
                (session_id, task_id),
            ).fetchone()

            if not session:
                raise ValueError("batch_session_closed")

            pending = conn.execute(
                "SELECT 1 FROM batch_commits "
                "WHERE session_id=? OR "
                "(project_id=? AND state='prepared')",
                (session_id, project_id),
            ).fetchone()

            if pending:
                raise ValueError("batch_commit_exists")

            legacy_table = conn.execute(
                "SELECT 1 FROM sqlite_master "
                "WHERE type='table' "
                "AND name='patch_commits'"
            ).fetchone()

            if legacy_table:
                legacy = conn.execute(
                    "SELECT 1 FROM patch_commits "
                    "WHERE session_id=? OR "
                    "(project_id=? AND state='prepared')",
                    (session_id, project_id),
                ).fetchone()

                if legacy:
                    raise ValueError(
                        "legacy_patch_commit_exists"
                    )

            protected = conn.execute(
                "SELECT path,digest FROM protected_tests "
                "WHERE project_id=?",
                (project_id,),
            )

            if any(
                before.get(row["path"]) != row["digest"]
                or after.get(row["path"]) != row["digest"]
                for row in protected
            ):
                raise ValueError("protected_test_changed")

            conn.execute("""
                INSERT INTO batch_commits (
                    session_id,
                    task_id,
                    project_id,
                    before_digest,
                    after_digest,
                    record_digest,
                    scope_digest,
                    expected_tests,
                    state,
                    created
                ) VALUES (
                    ?,?,?,?,?,?,?,?,'prepared',?
                )
            """, (
                session_id,
                task_id,
                project_id,
                record["before"],
                record["after"],
                record_digest(record),
                scope_digest(scope),
                record["expected_tests"],
                self.store.clock(),
            ))

            self.store.event(
                conn,
                task_id,
                "batch_commit_prepared",
                record["before"],
            )

        return "prepared"

    def binding(self, record, *, scope):
        validate_record(record)

        with self.store.tx() as conn:
            self.initialize(conn)

            row = conn.execute(
                "SELECT * FROM batch_commits "
                "WHERE session_id=?",
                (record["session_id"],),
            ).fetchone()

            if not row:
                raise ValueError("batch_commit_missing")

            row = dict(row)

            if (
                row["task_id"] != record["task_id"]
                or row["project_id"] != record["project_id"]
                or row["before_digest"] != record["before"]
                or row["after_digest"] != record["after"]
                or row["expected_tests"]
                    != record["expected_tests"]
                or row["record_digest"]
                    != record_digest(record)
                or row["scope_digest"]
                    != scope_digest(scope)
            ):
                raise ValueError("batch_binding_invalid")

            task = conn.execute(
                "SELECT * FROM tasks WHERE id=?",
                (row["task_id"],),
            ).fetchone()

            if not task or task["project_id"] != row["project_id"]:
                raise ValueError("batch_task_missing")

            required = (
                row["after_digest"]
                if row["state"] == "committed"
                else row["before_digest"]
            )

            if task["last_hash"] != required:
                raise ValueError("batch_task_checkpoint_changed")

            session = conn.execute(
                "SELECT * FROM sessions "
                "WHERE id=? AND task_id=?",
                (row["session_id"], row["task_id"]),
            ).fetchone()

            if not session:
                raise ValueError("batch_session_missing")

            if row["state"] == "committed":
                evidence = (
                    "unittest_passed="
                    + str(row["expected_tests"])
                )

                accepted = conn.execute(
                    "SELECT 1 FROM checkpoints "
                    "WHERE task_id=? AND session_id=? "
                    "AND digest=? AND evidence=?",
                    (
                        row["task_id"],
                        row["session_id"],
                        row["after_digest"],
                        evidence,
                    ),
                ).fetchone()

                if (
                    not accepted
                    or session["ended"] is None
                    or session["digest"] != required
                    or session["reason"]
                        != "batch_patch_verified"
                ):
                    raise ValueError(
                        "batch_commit_evidence_missing"
                    )

        return row

    def recover(self, record, *, scope):
        row = self.binding(record, scope=scope)

        self.validate_scope(record, scope)

        result = restore_batch(
            self.manager,
            record,
            scope=scope,
            sqlite_state=row["state"],
        )

        if row["state"] != "prepared":
            return result

        if result["checkpoint"] != record["before"]:
            raise RuntimeError("batch_rollback_invalid")

        if inventory(
            self.manager.path(record["project_id"])
        ) != scope["current_inventory"]:
            raise RuntimeError("batch_rollback_incomplete")

        with self.store.tx() as conn:
            fresh = conn.execute(
                "SELECT * FROM batch_commits "
                "WHERE session_id=?",
                (record["session_id"],),
            ).fetchone()

            if not fresh or dict(fresh) != row:
                raise ValueError("batch_commit_changed")

            task = conn.execute(
                "SELECT * FROM tasks WHERE id=?",
                (record["task_id"],),
            ).fetchone()

            if (
                not task
                or task["project_id"] != record["project_id"]
                or task["last_hash"] != record["before"]
            ):
                raise ValueError("batch_task_checkpoint_changed")

            conn.execute(
                "UPDATE batch_commits "
                "SET state='rolled_back',finished=? "
                "WHERE session_id=? AND state='prepared'",
                (
                    self.store.clock(),
                    record["session_id"],
                ),
            )

            self.store.event(
                conn,
                record["task_id"],
                "batch_commit_rolled_back",
                record["before"],
            )

        return result
