"""Durable, task-scoped patch history.

This module never grants API budget, changes task
allowance or promotes a candidate.
"""

import hashlib
import json
import re

DIGEST = re.compile(r"[a-f0-9]{64}")


def patch_fingerprint(path, before, after):
    if (
        not isinstance(path, str)
        or not re.fullmatch(
            r"src/[A-Za-z0-9_./-]{1,200}\.py", path
        )
        or any(
            part in ("", ".", "..")
            for part in path.split("/")
        )
    ):
        raise ValueError("invalid_patch_path")

    for value in (before, after):
        if (
            not isinstance(value, str)
            or DIGEST.fullmatch(value) is None
        ):
            raise ValueError("invalid_patch_digest")

    if before == after:
        raise ValueError("patch_no_progress")

    payload = json.dumps(
        [path, before, after],
        separators=(",", ":")
    ).encode("utf-8")

    return hashlib.sha256(payload).hexdigest()


class PatchHistory:
    def __init__(self, store):
        self.store = store

    @staticmethod
    def _validate_task(task_id):
        if type(task_id) is not int or task_id <= 0:
            raise ValueError("invalid_patch_task")

    @staticmethod
    def _validate_digest(value):
        if (
            not isinstance(value, str)
            or DIGEST.fullmatch(value) is None
        ):
            raise ValueError("invalid_patch_digest")

    @staticmethod
    def _initialize(conn):
        conn.execute("""
            CREATE TABLE IF NOT EXISTS direct_patch_history (
                task_id INTEGER NOT NULL,
                fingerprint TEXT NOT NULL,
                checkpoint TEXT NOT NULL,
                created REAL NOT NULL,
                PRIMARY KEY(task_id, fingerprint),
                FOREIGN KEY(task_id) REFERENCES tasks(id)
            )
        """)

    def register(self, task_id, checkpoint, fingerprint, *, max_total=None):
        self._validate_task(task_id)
        if max_total is not None and (
            type(max_total) is not int or not 1 <= max_total <= 20
        ):
            raise ValueError('invalid_patch_total_limit')
        self._validate_digest(checkpoint)
        self._validate_digest(fingerprint)

        with self.store.tx() as conn:
            task = conn.execute("""
                SELECT status, desired, last_hash
                FROM tasks WHERE id=?
            """, (task_id,)).fetchone()

            if (
                task is None
                or task["status"] != "running"
                or task["desired"]
                or self.store.value(conn, "paused") == "1"
            ):
                raise ValueError("patch_task_not_running")

            if task["last_hash"] != checkpoint:
                raise ValueError("patch_checkpoint_changed")

            if not conn.execute("""
                SELECT 1 FROM checkpoints
                WHERE task_id=? AND digest=?
            """, (task_id, checkpoint)).fetchone():
                raise ValueError("patch_checkpoint_missing")

            self._initialize(conn)

            if max_total is not None:
                count = conn.execute(
                    "SELECT COUNT(*) FROM direct_patch_history WHERE task_id=?",
                    (task_id,)
                ).fetchone()[0]

                if count >= max_total:
                    raise ValueError("patch_total_limit")

            cursor = conn.execute("""
                INSERT OR IGNORE INTO direct_patch_history
                (task_id, fingerprint, checkpoint, created)
                VALUES (?, ?, ?, ?)
            """, (
                task_id,
                fingerprint,
                checkpoint,
                self.store.clock()
            ))

            return cursor.rowcount == 1

    def count(self, task_id):
        self._validate_task(task_id)

        with self.store.tx() as conn:
            self._initialize(conn)

            return conn.execute("""
                SELECT COUNT(*)
                FROM direct_patch_history
                WHERE task_id=?
            """, (task_id,)).fetchone()[0]
