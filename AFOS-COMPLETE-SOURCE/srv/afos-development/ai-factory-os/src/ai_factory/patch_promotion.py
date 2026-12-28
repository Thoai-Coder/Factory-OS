"""Single-file promotion under an exclusive controller lock.

The caller must hold the controller lock.
No API calls or task-state changes are performed.
Crash reconciliation is handled separately.
"""

import hashlib
import os
import stat
import tempfile
from pathlib import Path

from .direct_patch import validate_source_path
from .workspace import inventory, sync_dir


def digest_inventory(content):
    return hashlib.sha256(
        "".join(
            name + chr(0) + value + chr(10)
            for name, value in sorted(content.items())
        ).encode()
    ).hexdigest()


def atomic_write(target, data, mode):
    fd, temporary = tempfile.mkstemp(
        prefix=".promotion-",
        dir=target.parent
    )

    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), mode)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())

        os.replace(temporary, target)
        sync_dir(target.parent)

    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def promote_verified_patch(
    workspace_manager,
    project_id,
    candidate,
    *,
    expected_inventory,
    allowed_paths,
    expected_tests,
    verifier,
    may_continue,
    journal=None,
):
    if os.geteuid() == 0:
        raise ValueError("patch_root_execution_denied")

    if type(expected_tests) is not int or expected_tests < 1:
        raise ValueError("invalid_expected_tests")

    if not may_continue():
        raise ValueError("patch_operator_stop")

    workspace = workspace_manager.path(project_id)
    candidate = Path(candidate)

    if candidate.is_symlink():
        raise ValueError("unsafe_candidate")

    candidate = candidate.resolve(strict=True)
    workspace = workspace.resolve(strict=True)

    if (
        candidate == workspace
        or candidate in workspace.parents
        or workspace in candidate.parents
    ):
        raise ValueError("unsafe_candidate")

    expected_inventory = dict(expected_inventory)

    if inventory(workspace) != expected_inventory:
        raise ValueError("patch_workspace_changed")

    proposed = inventory(candidate)

    if set(proposed) != set(expected_inventory):
        raise ValueError("patch_scope_violation")

    changed = [
        name for name in expected_inventory
        if proposed[name] != expected_inventory[name]
    ]

    if len(changed) != 1:
        raise ValueError("patch_scope_violation")

    name = changed[0]

    validate_source_path(name)

    if name not in allowed_paths:
        raise ValueError("patch_scope_violation")

    target = workspace / name

    old = target.read_bytes()
    new = (candidate / name).read_bytes()

    if (
        hashlib.sha256(old).hexdigest()
        != expected_inventory[name]
        or hashlib.sha256(new).hexdigest()
        != proposed[name]
    ):
        raise ValueError("patch_source_changed")

    mode = stat.S_IMODE(target.stat().st_mode)

    required = "unittest_passed=" + str(expected_tests)

    # Reverify the candidate before changing original source.
    ok, evidence = verifier(candidate)

    if ok is not True or evidence != required:
        raise ValueError("candidate_verification_failed")

    if inventory(candidate) != proposed:
        raise ValueError("patch_verifier_mutation")

    if inventory(workspace) != expected_inventory:
        raise ValueError("patch_workspace_changed")

    if not may_continue():
        raise ValueError("patch_operator_stop")

    before = workspace_manager.checkpoint(project_id)

    if before != digest_inventory(expected_inventory):
        raise ValueError("patch_checkpoint_changed")

    if inventory(
        workspace_manager.snapshots / before
    ) != expected_inventory:
        raise ValueError("patch_backup_integrity")

    if not may_continue():
        raise ValueError("patch_operator_stop")

    if inventory(workspace) != expected_inventory:
        raise ValueError("patch_workspace_changed")

    if journal is not None:
        journal.prepare(
            project_id,
            path=name,
            before=before,
            after=digest_inventory(proposed),
            old_sha256=expected_inventory[name],
            new_sha256=proposed[name],
            mode=mode,
        )

    try:
        if not may_continue():
            raise ValueError("patch_operator_stop")

        atomic_write(target, new, mode)

        if inventory(workspace) != proposed:
            raise ValueError("promotion_integrity_failed")

        if not may_continue():
            raise ValueError("patch_operator_stop")

        ok, evidence = verifier(workspace)

        if ok is not True or evidence != required:
            raise ValueError("promotion_verification_failed")

        if inventory(workspace) != proposed:
            raise ValueError("promotion_verifier_mutation")

        if not may_continue():
            raise ValueError("patch_operator_stop")

        after = workspace_manager.checkpoint(project_id)

        if after != digest_inventory(proposed):
            raise ValueError("promotion_checkpoint_failed")

        if not may_continue():
            raise ValueError("patch_operator_stop")

        if journal is not None:
            journal.commit(project_id)

        return {
            "status": "promoted",
            "before": before,
            "after": after,
            "path": name,
            "evidence": required,
        }

    except BaseException:
        if journal is not None:
            journal.recover(project_id)
            raise

        current = inventory(workspace)

        if current not in (expected_inventory, proposed):
            raise RuntimeError("promotion_external_mutation")

        atomic_write(target, old, mode)

        if inventory(workspace) != expected_inventory:
            raise RuntimeError("promotion_rollback_failed")

        if workspace_manager.checkpoint(project_id) != before:
            raise RuntimeError("promotion_rollback_failed")

        raise
