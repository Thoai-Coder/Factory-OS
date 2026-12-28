"""Coordinate localized repairs without bypassing existing safety gates."""

import hashlib
import json
import os
import shutil
import stat

from pathlib import Path

from .batch_bridge import BatchBridge
from .batch_catalog import BatchCatalog
from .batch_provider import BatchProvider
from .batch_journal import validate_record
from .failure_classifier import classify_failure
from .feedback_store import load_feedback
from .multi_patch import prepare_batch, verify_batch_candidate
from .patch_promotion import digest_inventory
from .patch_verifier import IndependentPatchVerifier
from .workspace import inventory


MAX_BATCH_ATTEMPTS = 4


def batch_fingerprint(before, after):
    if set(before) != set(after):
        raise ValueError("batch_file_set_changed")

    changes = [
        [path, before[path], after[path]]
        for path in sorted(before)
        if before[path] != after[path]
    ]

    if not 1 <= len(changes) <= 4:
        raise ValueError("batch_change_count_invalid")

    return hashlib.sha256(
        json.dumps(
            changes,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()


class BatchHistory:

    def __init__(self, store):
        self.store = store

    @staticmethod
    def initialize(conn):
        conn.execute("""
            CREATE TABLE IF NOT EXISTS batch_attempts (
                task_id INTEGER NOT NULL,
                session_id TEXT NOT NULL,
                checkpoint TEXT NOT NULL,
                fingerprint TEXT,
                PRIMARY KEY(task_id, session_id),
                FOREIGN KEY(task_id)
                    REFERENCES tasks(id),
                FOREIGN KEY(session_id)
                    REFERENCES sessions(id)
            )
        """)

        conn.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS
                batch_attempt_fingerprint
            ON batch_attempts(task_id, fingerprint)
            WHERE fingerprint IS NOT NULL
        """)

    def reserve(self, task_id, session_id, checkpoint):
        with self.store.tx() as conn:
            self.initialize(conn)

            task = conn.execute(
                "SELECT * FROM tasks WHERE id=?",
                (task_id,),
            ).fetchone()

            if (
                not task
                or task["status"] != "running"
                or task["desired"]
                or task["last_hash"] != checkpoint
                or self.store.value(conn, "paused") == "1"
            ):
                raise ValueError("batch_task_not_eligible")

            session = conn.execute(
                "SELECT 1 FROM sessions "
                "WHERE id=? AND task_id=? "
                "AND ended IS NULL",
                (session_id, task_id),
            ).fetchone()

            if not session:
                raise ValueError("batch_session_closed")

            count = conn.execute(
                "SELECT COUNT(*) FROM batch_attempts "
                "WHERE task_id=?",
                (task_id,),
            ).fetchone()[0]

            if count >= MAX_BATCH_ATTEMPTS:
                raise ValueError("batch_attempt_limit")

            existing = conn.execute(
                "SELECT 1 FROM batch_attempts "
                "WHERE task_id=? AND session_id=?",
                (task_id, session_id),
            ).fetchone()

            if existing:
                raise ValueError("batch_session_already_used")

            conn.execute(
                "INSERT INTO batch_attempts "
                "(task_id,session_id,checkpoint) "
                "VALUES (?,?,?)",
                (task_id, session_id, checkpoint),
            )

    def bind(
        self,
        task_id,
        session_id,
        checkpoint,
        fingerprint,
    ):
        with self.store.tx() as conn:
            self.initialize(conn)

            existing = conn.execute(
                "SELECT 1 FROM batch_attempts "
                "WHERE task_id=? AND fingerprint=?",
                (task_id, fingerprint),
            ).fetchone()

            if existing:
                raise ValueError("batch_duplicate_patch")

            changed = conn.execute(
                "UPDATE batch_attempts "
                "SET fingerprint=? "
                "WHERE task_id=? AND session_id=? "
                "AND checkpoint=? "
                "AND fingerprint IS NULL",
                (
                    fingerprint,
                    task_id,
                    session_id,
                    checkpoint,
                ),
            ).rowcount

            if changed != 1:
                raise ValueError("batch_attempt_binding_invalid")


def make_record(
    workspace,
    *,
    task_id,
    project_id,
    session_id,
    expected_tests,
    before,
    after,
):
    batch_fingerprint(before, after)

    if inventory(workspace) != before:
        raise ValueError("batch_workspace_changed")

    files = []

    for path in sorted(before):
        if before[path] == after[path]:
            continue

        if not path.startswith("src/"):
            raise ValueError("batch_test_repair_denied")

        target = Path(workspace) / path

        files.append({
            "path": path,
            "old_sha256": before[path],
            "new_sha256": after[path],
            "mode": stat.S_IMODE(
                target.stat().st_mode
            ),
        })

    record = {
        "version": 1,
        "task_id": task_id,
        "project_id": project_id,
        "session_id": session_id,
        "expected_tests": expected_tests,
        "before": digest_inventory(before),
        "after": digest_inventory(after),
        "files": files,
    }

    validate_record(record)

    return record


class BatchCoordinator:

    def __init__(self, store, provider, manager):
        if os.geteuid() == 0:
            raise ValueError("root_execution_denied")

        self.store = store
        self.provider = provider
        self.manager = manager

    def run(
        self,
        *,
        task_id,
        project_id,
        session_id,
        checkpoint,
        scope,
        locations,
        objective,
        expected_tests,
        source_export_authorized=False,
        known_secrets=(),
        stopping=lambda: False,
    ):
        if stopping():
            raise ValueError('operator_stop')
        if source_export_authorized is not True:
            raise ValueError("source_export_denied")

        if (
            type(expected_tests) is not int
            or expected_tests <= 0
        ):
            raise ValueError("batch_test_count_invalid")

        task = self.store.task(task_id)

        if (
            not task
            or task["project_id"] != project_id
            or task["status"] != "running"
            or task["last_hash"] != checkpoint
            or not self.store.may_continue(task_id)
        ):
            raise ValueError("batch_task_not_eligible")

        if scope["editable_new_tests"]:
            raise ValueError("batch_test_repair_denied")

        workspace = self.manager.path(project_id)
        before = inventory(workspace)

        if (
            before != scope["current_inventory"]
            or digest_inventory(before) != checkpoint
        ):
            raise ValueError("batch_workspace_changed")

        feedback = load_feedback(
            self.store,
            task_id,
            checkpoint,
        )

        if not feedback:
            raise ValueError("batch_feedback_missing")

        report = feedback.get(
            "report",
            feedback,
        )

        decision = classify_failure(
            "verification_failed",
            report,
        )

        if (
            decision.get("model_candidate") is not True
            or report.get("expected_tests") != expected_tests
        ):
            raise ValueError("batch_failure_not_eligible")

        worker = BatchProvider(
            self.provider,
            task_id=task_id,
            session_id=session_id,
            checkpoint=checkpoint,
            workspace=workspace,
            scope=scope,
            objective=objective,
            source_export_authorized=True,
        )

        if stopping():
            raise ValueError('operator_stop')
        if not worker.can_propose():
            raise ValueError("batch_budget_or_stop")

        history = BatchHistory(self.store)

        # Persist the attempt before contacting the provider.
        # Ambiguous requests must not be retried automatically.
        history.reserve(
            task_id,
            session_id,
            checkpoint,
        )

        if stopping():
            raise ValueError("operator_stop")

        proposal = worker.propose(
            locations=locations,
            feedback=report,
            known_secrets=known_secrets,
        )

        def may_continue():
            current = self.store.task(task_id)

            return bool(
                not stopping()
                and current
                and current["status"] == "running"
                and current["last_hash"] == checkpoint
                and self.store.may_continue(task_id)
            )

        if not may_continue():
            raise ValueError("operator_stop")

        prepared = prepare_batch(
            workspace,
            proposal["patches"],
            scope=scope,
            contexts=proposal["contexts"],
        )

        after = prepared["inventory"]

        fingerprint = batch_fingerprint(
            before,
            after,
        )

        history.bind(
            task_id,
            session_id,
            checkpoint,
            fingerprint,
        )

        parent = (
            Path(self.store.root)
            / "batch-candidates"
        )

        parent.mkdir(
            mode=0o700,
            exist_ok=True,
        )

        if (
            parent.is_symlink()
            or parent.stat().st_uid != os.geteuid()
            or parent.stat().st_mode & 0o077
        ):
            raise ValueError("batch_candidate_parent_invalid")

        verifier = IndependentPatchVerifier(
            expected_tests=expected_tests,
            may_continue=may_continue,
        )

        result = verify_batch_candidate(
            workspace,
            proposal["patches"],
            scope=scope,
            contexts=proposal["contexts"],
            candidate_parent=parent,
            verifier=verifier,
            may_continue=may_continue,
            expected_tests=expected_tests,
        )

        if result.get("status") != "verified":
            return {
                "status": "rejected",
                "reason": "verification_failed",
                "task_completed": False,
                "fallback_allowed": False,
            }

        candidate = Path(result["candidate"])

        try:
            if (
                candidate.is_symlink()
                or candidate.parent.resolve()
                    != parent.resolve()
                or inventory(candidate) != after
                or inventory(workspace) != before
            ):
                raise ValueError("batch_candidate_invalid")

            record = make_record(
                workspace,
                task_id=task_id,
                project_id=project_id,
                session_id=session_id,
                expected_tests=expected_tests,
                before=before,
                after=after,
            )

            catalog = BatchCatalog(
                BatchBridge(
                    self.store,
                    self.manager,
                )
            )

            if not may_continue():
                raise ValueError("operator_stop")

            committed = catalog.promote(
                record,
                candidate,
                scope=scope,
                may_continue=may_continue,
            )

            return {
                "status": committed["status"],
                "checkpoint": record["after"],
                "task_completed": False,
                "fallback_allowed": False,
            }

        finally:
            if (
                not candidate.is_symlink()
                and candidate.parent.resolve()
                    == parent.resolve()
                and candidate.is_dir()
                and shutil.rmtree.avoids_symlink_attacks
            ):
                shutil.rmtree(candidate)
