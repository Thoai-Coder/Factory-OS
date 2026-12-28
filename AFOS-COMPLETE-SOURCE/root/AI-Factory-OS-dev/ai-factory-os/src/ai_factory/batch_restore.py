"""Restore bounded batch changes from a verified checkpoint.

The caller must hold the exclusive controller lock.
SQLite state and scope must originate from trusted runtime metadata.
"""

import hashlib
import os
from pathlib import Path

from .batch_journal import validate_record
from .batch_recovery import recovery_plan
from .patch_promotion import atomic_write, digest_inventory
from .workspace import inventory


def restore_batch(
    manager,
    record,
    *,
    scope,
    sqlite_state,
):
    if os.geteuid() == 0:
        raise ValueError("root_execution_denied")

    validate_record(record)

    project_id = record["project_id"]
    workspace = manager.path(project_id)

    snapshot = manager.snapshots / record["before"]

    if snapshot.is_symlink() or not snapshot.is_dir():
        raise ValueError("rollback_snapshot_missing")

    before = inventory(snapshot)

    if digest_inventory(before) != record["before"]:
        raise ValueError("rollback_snapshot_corrupt")

    if before != scope["current_inventory"]:
        raise ValueError("rollback_scope_mismatch")

    after = dict(before)
    entries = {}

    for item in record["files"]:
        path = item["path"]

        if before.get(path) != item["old_sha256"]:
            raise ValueError("rollback_file_hash_mismatch")

        after[path] = item["new_sha256"]
        entries[path] = item

    if digest_inventory(after) != record["after"]:
        raise ValueError("rollback_after_digest_mismatch")

    current = inventory(workspace)

    plan = recovery_plan(
        before,
        after,
        current,
        scope=scope,
        sqlite_state=sqlite_state,
    )

    if set(plan["changed_paths"]) != set(entries):
        raise ValueError("rollback_record_scope_mismatch")

    if plan["action"] == "preserve_committed":
        accepted = manager.snapshots / record["after"]

        if accepted.is_symlink() or not accepted.is_dir():
            raise ValueError("committed_snapshot_missing")

        if inventory(accepted) != after:
            raise ValueError("committed_snapshot_corrupt")

        return {
            "status": "committed_preserved",
            "restored_paths": [],
            "checkpoint": record["after"],
        }

    if plan["action"] == "preserve_original":
        return {
            "status": "original_preserved",
            "restored_paths": [],
            "checkpoint": record["before"],
        }

    if sqlite_state != "prepared":
        raise ValueError("rollback_not_authorized")

    # Validate every original file before performing writes.
    originals = {}

    for path in plan["restore_paths"]:
        data = (snapshot / path).read_bytes()

        if hashlib.sha256(data).hexdigest() != before[path]:
            raise ValueError("rollback_source_changed")

        originals[path] = data

    expected = dict(current)
    restored = []

    for path in plan["restore_paths"]:
        if inventory(workspace) != expected:
            raise RuntimeError("rollback_workspace_changed")

        if inventory(snapshot) != before:
            raise RuntimeError("rollback_snapshot_changed")

        target = workspace / path

        if target.is_symlink() or not target.is_file():
            raise ValueError("rollback_target_invalid")

        atomic_write(
            target,
            originals[path],
            entries[path]["mode"],
        )

        expected[path] = before[path]

        if inventory(workspace) != expected:
            raise RuntimeError("rollback_write_mismatch")

        restored.append(path)

    if inventory(workspace) != before:
        raise RuntimeError("rollback_incomplete")

    if manager.checkpoint(project_id) != record["before"]:
        raise RuntimeError("rollback_checkpoint_mismatch")

    return {
        "status": "rolled_back",
        "restored_paths": restored,
        "checkpoint": record["before"],
    }
