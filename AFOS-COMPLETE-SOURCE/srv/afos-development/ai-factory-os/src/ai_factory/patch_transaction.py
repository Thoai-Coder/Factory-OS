"""Isolated candidate construction and independent verification."""

import os
import shutil
import tempfile
from pathlib import Path

from .direct_patch import prepare_patch, sha256
from .workspace import copy_tree, inventory, sync_dir


def verify_patch_candidate(
    workspace,
    proposal,
    *,
    allowed_paths,
    expected_inventory,
    candidate_parent,
    verifier,
    may_continue,
    expected_tests,
):
    """Build and verify an isolated candidate.

    Caller supplies trusted authorization and verifier.
    Never promotes a candidate into the original workspace.
    """

    if os.geteuid() == 0:
        raise ValueError("patch_root_execution_denied")

    if type(expected_tests) is not int or expected_tests < 1:
        raise ValueError("invalid_expected_tests")

    if not may_continue():
        raise ValueError("patch_operator_stop")

    workspace = Path(workspace).resolve(strict=True)
    parent = Path(candidate_parent).resolve(strict=True)

    if (
        not parent.is_dir()
        or parent == workspace
        or workspace in parent.parents
        or parent in workspace.parents
    ):
        raise ValueError("unsafe_candidate_parent")

    if parent.stat().st_uid != os.geteuid():
        raise ValueError("unsafe_candidate_owner")

    if parent.stat().st_mode & 0o077:
        raise ValueError("unsafe_candidate_permissions")

    prepared = prepare_patch(
        workspace,
        proposal,
        allowed_paths=allowed_paths,
        expected_inventory=expected_inventory,
    )

    candidate = Path(
        tempfile.mkdtemp(
            prefix="patch-candidate-",
            dir=parent,
        )
    )

    keep = False

    try:
        copy_tree(workspace, candidate)

        if inventory(candidate) != expected_inventory:
            raise ValueError("patch_copy_mismatch")

        if not may_continue():
            raise ValueError("patch_operator_stop")

        target = candidate / prepared["path"]

        if sha256(target.read_bytes()) != prepared["before_sha256"]:
            raise ValueError("patch_source_changed")

        data = prepared["replacement"].encode("utf-8")

        fd, temporary = tempfile.mkstemp(
            prefix=".patch-",
            dir=target.parent,
        )

        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())

            os.replace(temporary, target)
            sync_dir(target.parent)

        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

        expected = dict(expected_inventory)

        expected[prepared["path"]] = prepared["after_sha256"]

        if inventory(candidate) != expected:
            raise ValueError("patch_scope_violation")

        if inventory(workspace) != expected_inventory:
            raise ValueError("patch_workspace_changed")

        if not may_continue():
            raise ValueError("patch_operator_stop")

        ok, evidence = verifier(candidate)

        if inventory(candidate) != expected:
            raise ValueError("patch_verifier_mutation")

        if inventory(workspace) != expected_inventory:
            raise ValueError("patch_workspace_changed")

        if not may_continue():
            raise ValueError("patch_operator_stop")

        required = "unittest_passed=" + str(expected_tests)

        if ok is not True or evidence != required:
            return {
                "status": "rejected",
                "reason": "verification_failed",
                "candidate": None,
                "promoted": False,
            }

        keep = True

        return {
            "status": "verified",
            "reason": required,
            "candidate": str(candidate),
            "inventory": expected,
            "promoted": False,
        }

    finally:
        if not keep:
            shutil.rmtree(candidate)
            sync_dir(parent)
