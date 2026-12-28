"""Durable recovery catalog for batch transactions.

All mutating operations require the controller lock.
No provider access or task completion is performed.
"""

import json
import os

from pathlib import Path

from .batch_commit import (
    canonical,
    record_digest,
    scope_digest,
)
from .batch_journal import validate_record
from .batch_restart import recover_known_batch
from .patch_scope import build_repair_scope
from .workspace import inventory


MAX_CATALOG_BYTES = 1048576


def unique_object(pairs):
    result = {}

    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_catalog_key")

        result[key] = value

    return result


def encode_scope(scope):
    trusted = build_repair_scope(
        trusted_baseline=scope["trusted_baseline"],
        current_inventory=scope["current_inventory"],
        protected_tests=scope["protected_tests"],
        allowed_paths=scope["editable_paths"],
        authorized_new_tests=scope["editable_new_tests"],
    )

    return {
        "trusted_baseline": trusted["trusted_baseline"],
        "current_inventory": trusted["current_inventory"],
        "protected_tests": trusted["protected_tests"],
        "editable_paths": sorted(trusted["editable_paths"]),
        "editable_new_tests": sorted(
            trusted["editable_new_tests"]
        ),
    }


def decode_scope(value):
    if type(value) is not dict or set(value) != {
        "trusted_baseline",
        "current_inventory",
        "protected_tests",
        "editable_paths",
        "editable_new_tests",
    }:
        raise ValueError("catalog_scope_invalid")

    return build_repair_scope(
        trusted_baseline=value["trusted_baseline"],
        current_inventory=value["current_inventory"],
        protected_tests=value["protected_tests"],
        allowed_paths=value["editable_paths"],
        authorized_new_tests=value["editable_new_tests"],
    )


class BatchCatalog:

    def __init__(self, bridge):
        if os.geteuid() == 0:
            raise ValueError("root_execution_denied")

        self.bridge = bridge
        self.store = bridge.store

    @staticmethod
    def initialize(conn):
        conn.execute("""
            CREATE TABLE IF NOT EXISTS batch_catalog (
                session_id TEXT PRIMARY KEY,
                task_id INTEGER NOT NULL,
                project_id INTEGER NOT NULL,
                record_json TEXT NOT NULL,
                scope_json TEXT NOT NULL,
                record_digest TEXT NOT NULL,
                scope_digest TEXT NOT NULL,
                state TEXT NOT NULL CHECK (
                    state IN ('pending','resolved')
                ),
                FOREIGN KEY(session_id)
                    REFERENCES sessions(id),
                FOREIGN KEY(task_id)
                    REFERENCES tasks(id),
                FOREIGN KEY(project_id)
                    REFERENCES projects(id)
            )
        """)

        conn.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS
                batch_catalog_pending_project
            ON batch_catalog(project_id)
            WHERE state='pending'
        """)

    def register(self, record, *, scope):
        validate_record(record)

        before, _ = (
            self.bridge.commits.validate_scope(
                record,
                scope,
            )
        )

        workspace = self.bridge.manager.path(
            record["project_id"]
        )

        if inventory(workspace) != before:
            raise ValueError("catalog_workspace_changed")

        record_json = canonical(record)
        scope_json = canonical(encode_scope(scope))

        size = len(
            (record_json + scope_json).encode("utf-8")
        )

        if size > MAX_CATALOG_BYTES:
            raise ValueError("catalog_size_limit")

        with self.store.tx() as conn:
            self.initialize(conn)
            self.bridge.commits.initialize(conn)

            task = conn.execute(
                "SELECT * FROM tasks WHERE id=?",
                (record["task_id"],),
            ).fetchone()

            if (
                not task
                or task["project_id"] != record["project_id"]
                or task["status"] != "running"
                or task["desired"]
                or task["last_hash"] != record["before"]
                or self.store.value(conn, "paused") == "1"
            ):
                raise ValueError("catalog_task_not_eligible")

            session = conn.execute(
                "SELECT 1 FROM sessions "
                "WHERE id=? AND task_id=? "
                "AND ended IS NULL",
                (
                    record["session_id"],
                    record["task_id"],
                ),
            ).fetchone()

            if not session:
                raise ValueError("catalog_session_closed")

            exists = conn.execute(
                "SELECT 1 FROM batch_catalog "
                "WHERE session_id=? OR "
                "(project_id=? AND state='pending')",
                (
                    record["session_id"],
                    record["project_id"],
                ),
            ).fetchone()

            if exists:
                raise ValueError("catalog_already_exists")

            pending = conn.execute(
                "SELECT 1 FROM batch_commits "
                "WHERE project_id=? "
                "AND state='prepared'",
                (record["project_id"],),
            ).fetchone()

            if pending:
                raise ValueError("batch_commit_exists")

            conn.execute("""
                INSERT INTO batch_catalog (
                    session_id,
                    task_id,
                    project_id,
                    record_json,
                    scope_json,
                    record_digest,
                    scope_digest,
                    state
                ) VALUES (?,?,?,?,?,?,?,'pending')
            """, (
                record["session_id"],
                record["task_id"],
                record["project_id"],
                record_json,
                scope_json,
                record_digest(record),
                scope_digest(scope),
            ))

        return "registered"

    def load(self, session_id):
        with self.store.tx() as conn:
            self.initialize(conn)

            row = conn.execute(
                "SELECT * FROM batch_catalog "
                "WHERE session_id=?",
                (session_id,),
            ).fetchone()

        if not row:
            raise ValueError("catalog_missing")

        if len(
            (
                row["record_json"] + row["scope_json"]
            ).encode("utf-8")
        ) > MAX_CATALOG_BYTES:
            raise ValueError("catalog_size_limit")

        record = json.loads(
            row["record_json"],
            object_pairs_hook=unique_object,
        )

        scope = decode_scope(
            json.loads(
                row["scope_json"],
                object_pairs_hook=unique_object,
            )
        )

        validate_record(record)

        if (
            record["session_id"] != session_id
            or record["task_id"] != row["task_id"]
            or record["project_id"] != row["project_id"]
            or record_digest(record) != row["record_digest"]
            or scope_digest(scope) != row["scope_digest"]
        ):
            raise ValueError("catalog_binding_invalid")

        return record, scope, row["state"]

    def resolve(self, session_id):
        with self.store.tx() as conn:
            self.initialize(conn)

            changed = conn.execute(
                "UPDATE batch_catalog "
                "SET state='resolved' "
                "WHERE session_id=? AND state='pending'",
                (session_id,),
            ).rowcount

            if changed != 1:
                raise ValueError("catalog_not_pending")

    def recover_one(self, session_id):
        record, scope, state = self.load(
            session_id
        )

        if state != "pending":
            return {
                "status": "already_resolved"
            }

        with self.store.tx() as conn:
            self.bridge.commits.initialize(conn)

            row = conn.execute(
                "SELECT state FROM batch_commits "
                "WHERE session_id=?",
                (session_id,),
            ).fetchone()

        if row is None:
            before, _ = (
                self.bridge.commits.validate_scope(
                    record,
                    scope,
                )
            )

            if self.bridge.journal.read(
                record["project_id"]
            ) is not None:
                raise ValueError(
                    "catalog_unbound_journal"
                )

            if inventory(
                self.bridge.manager.path(
                    record["project_id"]
                )
            ) != before:
                raise ValueError(
                    "catalog_unbound_workspace_changed"
                )

            task = self.store.task(
                record["task_id"]
            )

            if (
                not task
                or task["project_id"] != record["project_id"]
                or task["last_hash"] != record["before"]
            ):
                raise ValueError(
                    "catalog_task_checkpoint_changed"
                )

            result = {
                "status": "original_preserved"
            }

        else:
            result = recover_known_batch(
                self.bridge,
                record,
                scope=scope,
            )

        self.resolve(session_id)

        return result

    def recover_all(self):
        with self.store.tx() as conn:
            self.initialize(conn)
            self.bridge.commits.initialize(conn)

            pending = [
                dict(row)
                for row in conn.execute(
                    "SELECT session_id,project_id "
                    "FROM batch_catalog "
                    "WHERE state='pending' "
                    "ORDER BY project_id"
                )
            ]

            unknown = conn.execute("""
                SELECT b.session_id
                FROM batch_commits b
                LEFT JOIN batch_catalog c
                    ON c.session_id=b.session_id
                    AND c.state='pending'
                WHERE b.state='prepared'
                    AND c.session_id IS NULL
            """).fetchone()

            if unknown:
                raise ValueError(
                    "uncatalogued_batch_commit"
                )

        projects = {
            row["project_id"]
            for row in pending
        }

        directory = Path(
            self.bridge.store.root
        ) / "batch-promotion-journal"

        # Unknown entries, including interrupted temporary
        # writes, are preserved and require review.
        for entry in directory.iterdir():
            if (
                entry.is_symlink()
                or not entry.is_file()
                or entry.name not in {
                    str(project) + ".json"
                    for project in projects
                }
            ):
                raise ValueError(
                    "unknown_batch_journal_entry"
                )

        # Validate every catalog binding before recovery.
        for row in pending:
            self.load(row["session_id"])

        results = []

        for row in pending:
            results.append(
                self.recover_one(
                    row["session_id"]
                )
            )

        return results

    def promote(
        self,
        record,
        candidate,
        *,
        scope,
        may_continue,
    ):
        if not may_continue():
            raise ValueError("operator_stop")

        self.register(
            record,
            scope=scope,
        )

        result = self.bridge.promote(
            record,
            candidate,
            scope=scope,
            may_continue=may_continue,
        )

        self.recover_one(
            record["session_id"]
        )

        return result
