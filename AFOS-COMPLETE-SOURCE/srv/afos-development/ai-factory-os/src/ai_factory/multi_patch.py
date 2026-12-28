"""Isolated preparation and verification of multi-file repairs."""

import ast
import json
import os
import shutil
import tempfile

from pathlib import Path

from .localized_patch import (
    MAX_FILE_BYTES,
    MAX_FRAGMENT_BYTES,
    MAX_EDITS,
    sha256,
)
from .patch_scope import (
    MAX_REPAIR_FILES,
    validate_context_binding,
    validate_repair_inventory,
)
from .patch_promotion import atomic_write
from .workspace import inventory, copy_tree, sync_dir


MAX_BATCH_BYTES = 65536


def prepare_batch(
    workspace,
    proposals,
    *,
    scope,
    contexts,
):
    workspace = Path(workspace)
    baseline = scope["current_inventory"]

    if inventory(workspace) != baseline:
        raise ValueError("workspace_changed")

    if type(proposals) is not list:
        raise ValueError("invalid_batch")

    if not 1 <= len(proposals) <= MAX_REPAIR_FILES:
        raise ValueError("batch_file_limit")

    wire = json.dumps(
        proposals,
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")

    if len(wire) > MAX_BATCH_BYTES:
        raise ValueError("batch_size_limit")

    replacements = {}
    expected = dict(baseline)

    for proposal in proposals:
        if type(proposal) is not dict:
            raise ValueError("invalid_proposal")

        if set(proposal) != {
            "path", "before_sha256", "edits"
        }:
            raise ValueError("invalid_proposal_fields")

        path = proposal["path"]

        if type(path) is not str:
            raise ValueError("invalid_path")

        if path not in scope["editable_paths"]:
            raise ValueError("path_not_authorized")

        if path in replacements:
            raise ValueError("duplicate_patch_path")

        if path not in contexts:
            raise ValueError("missing_trusted_context")

        target = workspace / path

        if target.is_symlink() or not target.is_file():
            raise ValueError("invalid_target")

        if target.stat().st_size > MAX_FILE_BYTES:
            raise ValueError("source_too_large")

        original = target.read_bytes()

        if len(original) > MAX_FILE_BYTES:
            raise ValueError("source_too_large")

        if sha256(original) != baseline[path]:
            raise ValueError("source_hash_mismatch")

        validate_context_binding(
            proposal,
            contexts[path],
            original=original,
        )

        edits = proposal["edits"]

        if not 1 <= len(edits) <= MAX_EDITS:
            raise ValueError("edit_limit")

        resolved = []

        for edit in edits:
            old = edit["old"].encode("utf-8")
            new = edit["new"].encode("utf-8")

            if not old or old == new:
                raise ValueError("invalid_edit")

            if max(len(old), len(new)) > MAX_FRAGMENT_BYTES:
                raise ValueError("fragment_limit")

            if b"\x00" in old or b"\x00" in new:
                raise ValueError("invalid_fragment")

            start = original.find(old)

            if start < 0:
                raise ValueError("fragment_missing")

            if original.find(old, start + 1) >= 0:
                raise ValueError("fragment_ambiguous")

            resolved.append(
                (start, start + len(old), new)
            )

        resolved.sort(key=lambda item: item[0])

        for left, right in zip(
            resolved, resolved[1:]
        ):
            if left[1] > right[0]:
                raise ValueError("overlapping_edits")

        replacement = original

        for start, end, new in reversed(resolved):
            replacement = (
                replacement[:start]
                + new
                + replacement[end:]
            )

        if not replacement or replacement == original:
            raise ValueError("unchanged_file")

        if len(replacement) > MAX_FILE_BYTES:
            raise ValueError("replacement_too_large")

        try:
            tree = ast.parse(
                replacement.decode("utf-8"),
                filename=path,
            )
            compile(tree, path, "exec")
        except (SyntaxError, UnicodeError, ValueError):
            raise ValueError("invalid_python")

        replacements[path] = replacement
        expected[path] = sha256(replacement)

    changed = validate_repair_inventory(
        scope, expected
    )

    if inventory(workspace) != baseline:
        raise ValueError("workspace_changed")

    return {
        "replacements": replacements,
        "inventory": expected,
        "changed_paths": changed,
        "execution_authorized": False,
    }


def verify_batch_candidate(
    workspace,
    proposals,
    *,
    scope,
    contexts,
    candidate_parent,
    verifier,
    may_continue,
    expected_tests,
):
    if os.getuid() == 0:
        raise ValueError("root_execution_denied")

    if type(expected_tests) is not int or expected_tests < 1:
        raise ValueError("invalid_expected_tests")

    if not may_continue():
        raise ValueError("operator_stop")

    workspace = Path(workspace).resolve(strict=True)
    parent = Path(candidate_parent)

    if parent.is_symlink():
        raise ValueError("invalid_candidate_parent")

    parent = parent.resolve(strict=True)

    if (
        parent == workspace
        or parent in workspace.parents
        or workspace in parent.parents
    ):
        raise ValueError("candidate_path_overlap")

    info = parent.stat()

    if (
        not parent.is_dir()
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
    ):
        raise ValueError("invalid_candidate_parent")

    baseline = scope["current_inventory"]

    prepared = prepare_batch(
        workspace,
        proposals,
        scope=scope,
        contexts=contexts,
    )

    if not may_continue():
        raise ValueError("operator_stop")

    candidate = Path(tempfile.mkdtemp(
        prefix="patch-candidate-",
        dir=parent,
    ))

    keep = False

    try:
        copy_tree(workspace, candidate)

        if inventory(candidate) != baseline:
            raise RuntimeError("candidate_copy_mismatch")

        for path, replacement in sorted(
            prepared["replacements"].items()
        ):
            if not may_continue():
                raise ValueError("operator_stop")

            target = candidate / path

            if sha256(target.read_bytes()) != baseline[path]:
                raise RuntimeError("candidate_hash_mismatch")

            atomic_write(
                target,
                replacement,
                target.stat().st_mode & 0o777,
            )

        expected = prepared["inventory"]

        if inventory(candidate) != expected:
            raise RuntimeError("candidate_inventory_mismatch")

        validate_repair_inventory(scope, expected)

        if inventory(workspace) != baseline:
            raise RuntimeError("original_workspace_changed")

        if not may_continue():
            raise ValueError("operator_stop")

        ok, evidence = verifier(candidate)

        if inventory(workspace) != baseline:
            raise RuntimeError("original_workspace_changed")

        if inventory(candidate) != expected:
            raise RuntimeError("verifier_changed_candidate")

        if not may_continue():
            raise ValueError("operator_stop")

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
            "candidate": str(candidate),
            "inventory": expected,
            "changed_paths": sorted(
                prepared["changed_paths"]
            ),
            "evidence": required,
            "promoted": False,
        }

    finally:
        if not keep:
            shutil.rmtree(candidate)
            sync_dir(parent)
