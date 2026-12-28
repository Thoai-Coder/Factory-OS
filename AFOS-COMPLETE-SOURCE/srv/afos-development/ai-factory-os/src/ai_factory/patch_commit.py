"""Durable task-bound patch commit metadata.

The caller must hold the exclusive controller lock.
Filesystem recovery must complete before normal task recovery.
"""

import os
import re

from .workspace import inventory
from .patch_promotion import digest_inventory
from .feedback_store import clear_feedback


def valid_digest(value):
    return (
        isinstance(value, str)
        and re.fullmatch(r"[a-f0-9]{64}", value)
        is not None
    )


class PatchCommit:

    def __init__(self, store, manager):
        self.store = store
        self.manager = manager

    @staticmethod
    def initialize(conn):
        conn.execute("""
            CREATE TABLE IF NOT EXISTS patch_commits (
                session_id TEXT PRIMARY KEY,
                task_id INTEGER NOT NULL,
                project_id INTEGER NOT NULL,
                before_digest TEXT NOT NULL,
                after_digest TEXT NOT NULL,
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

    @staticmethod
    def require_nonroot():
        if os.geteuid() == 0:
            raise ValueError(
                "patch_root_execution_denied"
            )

    def snapshot(self, digest):
        if not valid_digest(digest):
            raise ValueError("invalid_patch_digest")

        path = self.manager.snapshots / digest

        if path.is_symlink() or not path.is_dir():
            raise ValueError(
                "patch_snapshot_missing"
            )

        content = inventory(path)

        if digest_inventory(content) != digest:
            raise ValueError(
                "patch_snapshot_corrupt"
            )

        return content

    def current_digest(self, project_id):
        return digest_inventory(
            inventory(
                self.manager.path(project_id)
            )
        )

    def prepare(
        self,
        *,
        task_id,
        project_id,
        session_id,
        before,
        after,
        expected_tests,
    ):
        self.require_nonroot()

        if (
            type(task_id) is not int
            or task_id <= 0
            or type(project_id) is not int
            or project_id <= 0
            or not isinstance(session_id, str)
            or not session_id
            or not valid_digest(before)
            or not valid_digest(after)
            or before == after
            or type(expected_tests) is not int
            or expected_tests < 1
        ):
            raise ValueError(
                "invalid_patch_commit"
            )

        self.snapshot(before)

        if self.current_digest(project_id) != before:
            raise ValueError(
                "patch_workspace_changed"
            )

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
                or task["last_hash"] != before
                or self.store.value(
                    conn, "paused"
                ) == "1"
            ):
                raise ValueError(
                    "patch_task_not_eligible"
                )

            session = conn.execute(
                "SELECT id FROM sessions "
                "WHERE id=? AND task_id=? "
                "AND ended IS NULL",
                (session_id, task_id),
            ).fetchone()

            if not session:
                raise ValueError(
                    "patch_session_closed"
                )

            existing = conn.execute(
                "SELECT 1 FROM patch_commits "
                "WHERE session_id=? "
                "OR (project_id=? "
                "AND state='prepared')",
                (session_id, project_id),
            ).fetchone()

            if existing:
                raise ValueError(
                    "patch_commit_exists"
                )

            conn.execute("""
                INSERT INTO patch_commits (
                    session_id,
                    task_id,
                    project_id,
                    before_digest,
                    after_digest,
                    expected_tests,
                    state,
                    created
                ) VALUES (
                    ?,?,?,?,?,?,'prepared',?
                )
            """, (
                session_id,
                task_id,
                project_id,
                before,
                after,
                expected_tests,
                self.store.clock(),
            ))

            self.store.event(
                conn,
                task_id,
                "patch_commit_prepared",
                before,
            )

    def record(self, session_id):
        with self.store.tx() as conn:
            self.initialize(conn)

            row = conn.execute(
                "SELECT * FROM patch_commits "
                "WHERE session_id=?",
                (session_id,),
            ).fetchone()

            return dict(row) if row else None

    def confirm(self, session_id, *, evidence):
        self.require_nonroot()

        record = self.record(session_id)

        if (
            not record
            or record["state"] != "prepared"
        ):
            raise ValueError(
                "patch_commit_not_prepared"
            )

        required = (
            "unittest_passed="
            + str(record["expected_tests"])
        )

        if evidence != required:
            raise ValueError(
                "patch_evidence_mismatch"
            )

        before = self.snapshot(
            record["before_digest"]
        )

        after = self.snapshot(
            record["after_digest"]
        )

        if set(before) != set(after):
            raise ValueError(
                "patch_inventory_changed"
            )

        changed = {
            name for name in before
            if before[name] != after[name]
        }

        from .direct_patch import validate_source_path

        if len(changed) != 1:
            raise ValueError(
                "patch_scope_changed"
            )

        validate_source_path(next(iter(changed)))

        if self.current_digest(
            record["project_id"]
        ) != record["after_digest"]:
            raise ValueError(
                "patch_workspace_changed"
            )

        with self.store.tx() as conn:
            row = conn.execute(
                "SELECT * FROM patch_commits "
                "WHERE session_id=?",
                (session_id,),
            ).fetchone()

            if (
                not row
                or dict(row) != record
            ):
                raise ValueError(
                    "patch_commit_changed"
                )

            task = conn.execute(
                "SELECT * FROM tasks WHERE id=?",
                (record["task_id"],),
            ).fetchone()

            if (
                not task
                or task["project_id"]
                != record["project_id"]
                or task["status"] != "running"
                or task["desired"]
                or task["last_hash"]
                != record["before_digest"]
                or self.store.value(
                    conn, "paused"
                ) == "1"
            ):
                raise ValueError(
                    "patch_task_not_eligible"
                )

            now = self.store.clock()
            task_id = record["task_id"]
            digest = record["after_digest"]

            n = conn.execute(
                "UPDATE sessions "
                "SET ended=?,reason=?,digest=? "
                "WHERE id=? AND task_id=? "
                "AND ended IS NULL",
                (
                    now,
                    "direct_patch_verified",
                    digest,
                    session_id,
                    task_id,
                ),
            ).rowcount

            if n != 1:
                raise ValueError(
                    "patch_session_closed"
                )

            seen = conn.execute(
                "SELECT 1 FROM checkpoints "
                "WHERE task_id=? AND digest=?",
                (task_id, digest),
            ).fetchone()

            conn.execute("""
                INSERT INTO checkpoints (
                    task_id,
                    session_id,
                    digest,
                    created,
                    evidence
                ) VALUES (?,?,?,?,?)
            """, (
                task_id,
                session_id,
                digest,
                now,
                required,
            ))

            conn.execute(
                "UPDATE tasks "
                "SET last_hash=?,stale=?,"
                "rotations=rotations+1 "
                "WHERE id=?",
                (
                    digest,
                    task["stale"] + 1 if seen else 0,
                    task_id,
                ),
            )

            clear_feedback(conn, task_id)

            conn.execute(
                "UPDATE patch_commits "
                "SET state='committed',finished=? "
                "WHERE session_id=?",
                (now, session_id),
            )

            self.store.event(
                conn,
                task_id,
                "patch_commit_confirmed",
                digest,
            )

        return {
            "status": "committed",
            "checkpoint": digest,
            "evidence": required,
            "task_completed": False,
        }

    def recovery_action(self, session_id):
        self.require_nonroot()

        record = self.record(session_id)

        if not record:
            raise ValueError(
                "patch_commit_missing"
            )

        current = self.current_digest(
            record["project_id"]
        )

        task = self.store.task(
            record["task_id"]
        )

        if (
            not task
            or task["project_id"]
            != record["project_id"]
        ):
            raise ValueError(
                "patch_task_missing"
            )

        before = record["before_digest"]
        after = record["after_digest"]

        if record["state"] == "committed":
            self.snapshot(after)

            if (
                current != after
                or task["last_hash"] != after
            ):
                raise ValueError(
                    "patch_commit_inconsistent"
                )

            rows = self.store.read(
                "SELECT 1 FROM checkpoints "
                "WHERE task_id=? "
                "AND session_id=? "
                "AND digest=? AND evidence=?",
                (
                    record["task_id"],
                    session_id,
                    after,
                    "unittest_passed="
                    + str(record["expected_tests"]),
                ),
            )

            if not rows:
                raise ValueError(
                    "patch_commit_evidence_missing"
                )

            return "preserve_committed"

        self.snapshot(before)

        if task["last_hash"] != before:
            raise ValueError(
                "patch_commit_inconsistent"
            )

        if current == before:
            return "preserve_original"

        if (
            current == after
            and record["state"] == "prepared"
        ):
            return "rollback_required"

        raise ValueError(
            "patch_workspace_changed"
        )

    def mark_rolled_back(self, session_id):
        self.require_nonroot()

        if self.recovery_action(
            session_id
        ) != "preserve_original":
            raise ValueError(
                "patch_rollback_not_verified"
            )

        with self.store.tx() as conn:
            row = conn.execute(
                "SELECT * FROM patch_commits "
                "WHERE session_id=?",
                (session_id,),
            ).fetchone()

            if row["state"] == "rolled_back":
                return False

            if row["state"] != "prepared":
                raise ValueError(
                    "patch_commit_not_prepared"
                )

            conn.execute(
                "UPDATE patch_commits "
                "SET state='rolled_back',finished=? "
                "WHERE session_id=?",
                (
                    self.store.clock(),
                    session_id,
                ),
            )

            self.store.event(
                conn,
                row["task_id"],
                "patch_commit_rolled_back",
                row["before_digest"],
            )

        return True
