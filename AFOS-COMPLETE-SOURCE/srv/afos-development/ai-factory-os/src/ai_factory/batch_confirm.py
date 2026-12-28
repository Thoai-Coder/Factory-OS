"""Atomic SQLite acceptance for independently verified batch repairs.

The caller must hold the exclusive controller lock.
No provider calls or task completion are performed here.
"""

import os

from .batch_commit import BatchCommit
from .batch_journal import validate_record
from .feedback_store import clear_feedback
from .workspace import inventory


def confirm_batch(
    commits,
    record,
    *,
    scope,
    verifier,
    may_continue,
):
    if os.geteuid() == 0:
        raise ValueError("root_execution_denied")

    if not isinstance(commits, BatchCommit):
        raise ValueError("invalid_batch_commit_store")

    validate_record(record)

    if not may_continue():
        raise ValueError("operator_stop")

    # Test modifications require a separate semantic acceptance gate.
    if any(
        item["path"].startswith("tests/")
        for item in record["files"]
    ):
        raise ValueError("test_repair_gate_required")

    binding = commits.binding(
        record, scope=scope
    )

    if binding["state"] != "prepared":
        raise ValueError("batch_commit_not_prepared")

    before, after = commits.validate_scope(
        record, scope
    )

    if commits.snapshot(record["after"]) != after:
        raise ValueError("batch_snapshot_mismatch")

    workspace = commits.manager.path(
        record["project_id"]
    )

    if inventory(workspace) != after:
        raise ValueError("batch_workspace_changed")

    required = (
        "unittest_passed="
        + str(record["expected_tests"])
    )

    ok, evidence = verifier(workspace)

    if ok is not True or evidence != required:
        raise ValueError("batch_verification_failed")

    if inventory(workspace) != after:
        raise ValueError("batch_verifier_mutation")

    if commits.snapshot(record["before"]) != before:
        raise ValueError("batch_snapshot_changed")

    if commits.snapshot(record["after"]) != after:
        raise ValueError("batch_snapshot_changed")

    if not may_continue():
        raise ValueError("operator_stop")

    store = commits.store
    task_id = record["task_id"]
    session_id = record["session_id"]
    project_id = record["project_id"]
    digest = record["after"]

    with store.tx() as conn:
        fresh = conn.execute(
            "SELECT * FROM batch_commits "
            "WHERE session_id=?",
            (session_id,),
        ).fetchone()

        if not fresh or dict(fresh) != binding:
            raise ValueError("batch_commit_changed")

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
            or store.value(conn, "paused") == "1"
        ):
            raise ValueError("batch_task_not_eligible")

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

        if inventory(workspace) != after:
            raise ValueError("batch_workspace_changed")

        now = store.clock()

        changed = conn.execute(
            "UPDATE sessions "
            "SET ended=?,reason=?,digest=? "
            "WHERE id=? AND task_id=? "
            "AND ended IS NULL",
            (
                now,
                "batch_patch_verified",
                digest,
                session_id,
                task_id,
            ),
        ).rowcount

        if changed != 1:
            raise ValueError("batch_session_closed")

        seen = conn.execute(
            "SELECT 1 FROM checkpoints "
            "WHERE task_id=? AND digest=?",
            (task_id, digest),
        ).fetchone()

        conn.execute(
            "INSERT INTO checkpoints "
            "(task_id,session_id,digest,created,evidence) "
            "VALUES (?,?,?,?,?)",
            (
                task_id,
                session_id,
                digest,
                now,
                required,
            ),
        )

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

        changed = conn.execute(
            "UPDATE batch_commits "
            "SET state='committed',finished=? "
            "WHERE session_id=? AND state='prepared'",
            (now, session_id),
        ).rowcount

        if changed != 1:
            raise ValueError("batch_commit_changed")

        store.event(
            conn,
            task_id,
            "batch_commit_confirmed",
            digest,
        )

    return {
        "status": "committed",
        "checkpoint": digest,
        "evidence": required,
        "task_completed": False,
    }
