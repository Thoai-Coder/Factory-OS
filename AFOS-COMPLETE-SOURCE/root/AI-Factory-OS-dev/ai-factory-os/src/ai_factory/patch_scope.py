"""Fail-closed scope checks for bounded repair proposals."""

import re
from pathlib import PurePosixPath

from .direct_patch import validate_source_path
from .localized_patch import sha256


MAX_REPAIR_FILES = 4


def valid_digest(value):
    return (
        type(value) is str
        and re.fullmatch(r"[0-9a-f]{64}", value)
        is not None
    )


def validate_test_path(path):
    if type(path) is not str:
        raise ValueError("invalid_test_path")

    if not re.fullmatch(
        r"tests/test_[A-Za-z0-9_]+\.py", path
    ):
        raise ValueError("invalid_test_path")

    if str(PurePosixPath(path)) != path:
        raise ValueError("invalid_test_path")

    return path


def validate_inventory(content):
    if type(content) is not dict:
        raise ValueError("invalid_inventory")

    for path, digest in content.items():
        if type(path) is not str or not valid_digest(digest):
            raise ValueError("invalid_inventory_entry")


def build_repair_scope(
    *,
    trusted_baseline,
    current_inventory,
    protected_tests,
    allowed_paths,
    authorized_new_tests=(),
):
    validate_inventory(trusted_baseline)
    validate_inventory(current_inventory)
    validate_inventory(protected_tests)

    allowed = frozenset(allowed_paths)
    new_tests = frozenset(authorized_new_tests)

    if not allowed:
        raise ValueError("empty_repair_scope")

    if not set(trusted_baseline) <= set(current_inventory):
        raise ValueError("baseline_file_removed")

    for path, digest in protected_tests.items():
        if not path.startswith("tests/"):
            raise ValueError("invalid_protected_test")

        if current_inventory.get(path) != digest:
            raise ValueError("protected_test_changed")

    for path, digest in trusted_baseline.items():
        if path.startswith("tests/"):
            if current_inventory.get(path) != digest:
                raise ValueError("baseline_test_changed")

        if current_inventory[path] != digest:
            if path not in allowed:
                raise ValueError("unauthorized_existing_change")

    added = set(current_inventory) - set(trusted_baseline)

    if not added <= new_tests:
        raise ValueError("unauthorized_added_file")

    for path in new_tests:
        validate_test_path(path)

        if path not in allowed:
            raise ValueError("test_not_in_allowed_scope")

        if path in trusted_baseline:
            raise ValueError("baseline_test_not_editable")

        if path in protected_tests:
            raise ValueError("accepted_test_not_editable")

        if path not in current_inventory:
            raise ValueError("new_test_not_present")

    editable = set()

    for path in allowed:
        if path.startswith("tests/"):
            validate_test_path(path)

            if path not in new_tests:
                raise ValueError("test_edit_not_authorized")

        else:
            validate_source_path(path)

            if path not in trusted_baseline:
                raise ValueError("source_not_in_baseline")

        if path not in current_inventory:
            raise ValueError("repair_file_missing")

        editable.add(path)

    return {
        "version": 1,
        "editable_paths": frozenset(editable),
        "editable_new_tests": new_tests,
        "protected_tests": dict(protected_tests),
        "trusted_baseline": dict(trusted_baseline),
        "current_inventory": dict(current_inventory),
        "execution_authorized": False,
    }


def validate_repair_inventory(scope, candidate):
    validate_inventory(candidate)

    current = scope["current_inventory"]

    if set(candidate) != set(current):
        raise ValueError("candidate_file_set_changed")

    changed = {
        path
        for path in current
        if candidate[path] != current[path]
    }

    if not changed:
        raise ValueError("candidate_unchanged")

    if len(changed) > MAX_REPAIR_FILES:
        raise ValueError("repair_file_limit")

    if not changed <= scope["editable_paths"]:
        raise ValueError("candidate_scope_violation")

    for path, digest in scope["protected_tests"].items():
        if candidate.get(path) != digest:
            raise ValueError("protected_test_changed")

    for path, digest in scope["trusted_baseline"].items():
        if path.startswith("tests/"):
            if candidate.get(path) != digest:
                raise ValueError("baseline_test_changed")

    return frozenset(changed)


def validate_context_binding(
    proposal,
    context,
    *,
    original,
):
    if type(original) is not bytes:
        raise ValueError("invalid_original_source")

    if type(proposal) is not dict:
        raise ValueError("invalid_proposal")

    if set(proposal) != {
        "path", "before_sha256", "edits"
    }:
        raise ValueError("invalid_proposal_fields")

    if proposal["path"] != context["path"]:
        raise ValueError("context_path_mismatch")

    digest = sha256(original)

    if (
        proposal["before_sha256"] != digest
        or context["before_sha256"] != digest
    ):
        raise ValueError("context_checkpoint_mismatch")

    try:
        source_lines = original.decode(
            "utf-8"
        ).splitlines(keepends=True)
    except UnicodeError:
        raise ValueError("invalid_original_encoding")

    offsets = [0]

    for line in source_lines:
        offsets.append(
            offsets[-1] + len(line.encode("utf-8"))
        )

    regions = []

    fragments = context.get("fragments")

    if type(fragments) is not list:
        raise ValueError("invalid_context_fragments")

    if not 1 <= len(fragments) <= 4:
        raise ValueError("context_fragment_limit")

    for fragment in fragments:
        start = fragment["start"]
        end = fragment["end"]

        if (
            type(start) is not int
            or type(end) is not int
            or not 1 <= start <= end <= len(source_lines)
        ):
            raise ValueError("invalid_context_region")

        left = offsets[start - 1]
        right = offsets[end]

        raw = original[left:right]

        if (
            raw.decode("utf-8") != fragment["source"]
            or sha256(raw) != fragment["fragment_sha256"]
        ):
            raise ValueError("context_fragment_mismatch")

        regions.append((left, right))

    edits = proposal["edits"]

    if type(edits) is not list or not 1 <= len(edits) <= 4:
        raise ValueError("invalid_edit_count")

    for edit in edits:
        if type(edit) is not dict:
            raise ValueError("invalid_edit")

        if set(edit) != {"old", "new"}:
            raise ValueError("invalid_edit_fields")

        if (
            type(edit["old"]) is not str
            or type(edit["new"]) is not str
        ):
            raise ValueError("invalid_fragment")

        old = edit["old"].encode("utf-8")

        if not old:
            raise ValueError("empty_fragment")

        start = original.find(old)

        if start < 0:
            raise ValueError("fragment_not_found")

        if original.find(old, start + 1) >= 0:
            raise ValueError("ambiguous_fragment")

        end = start + len(old)

        if not any(
            left <= start and end <= right
            for left, right in regions
        ):
            raise ValueError("edit_outside_exported_context")

    return True
