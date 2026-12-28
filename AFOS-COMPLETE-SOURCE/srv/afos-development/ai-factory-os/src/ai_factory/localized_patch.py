"""Bounded, non-executing localized Python patch preparation."""

import ast
import hashlib
import json
from pathlib import Path

from .direct_patch import validate_source_path
from .workspace import inventory


MAX_FILE_BYTES = 262144
MAX_FRAGMENT_BYTES = 8192
MAX_EDITS = 4
MAX_PROPOSAL_BYTES = 32768


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def prepare_localized_patch(
    workspace,
    proposal,
    *,
    allowed_paths,
    expected_inventory,
):
    if type(proposal) is not dict:
        raise ValueError("invalid_proposal")

    if set(proposal) != {
        "path", "before_sha256", "edits"
    }:
        raise ValueError("invalid_proposal_fields")

    try:
        wire = json.dumps(
            proposal,
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError):
        raise ValueError("invalid_proposal_encoding")

    if len(wire) > MAX_PROPOSAL_BYTES:
        raise ValueError("proposal_too_large")

    path = proposal["path"]
    validate_source_path(path)

    if path not in frozenset(allowed_paths):
        raise ValueError("path_not_authorized")

    expected = expected_inventory.get(path)

    if not expected:
        raise ValueError("source_not_in_baseline")

    if proposal["before_sha256"] != expected:
        raise ValueError("checkpoint_mismatch")

    workspace = Path(workspace)

    if inventory(workspace) != expected_inventory:
        raise ValueError("workspace_changed")

    target = workspace / path

    if target.is_symlink() or not target.is_file():
        raise ValueError("invalid_source_file")

    if target.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("source_too_large")

    original = target.read_bytes()

    if len(original) > MAX_FILE_BYTES:
        raise ValueError("source_too_large")

    if sha256(original) != expected:
        raise ValueError("source_hash_mismatch")

    if b"\x00" in original:
        raise ValueError("invalid_source")

    try:
        original.decode("utf-8")
    except UnicodeError:
        raise ValueError("invalid_source_encoding")

    edits = proposal["edits"]

    if type(edits) is not list:
        raise ValueError("invalid_edits")

    if not 1 <= len(edits) <= MAX_EDITS:
        raise ValueError("edit_count_limit")

    resolved = []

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

        try:
            old = edit["old"].encode("utf-8")
            new = edit["new"].encode("utf-8")
        except UnicodeError:
            raise ValueError("invalid_fragment_encoding")

        if not old or old == new:
            raise ValueError("empty_or_unchanged_edit")

        if (
            len(old) > MAX_FRAGMENT_BYTES
            or len(new) > MAX_FRAGMENT_BYTES
        ):
            raise ValueError("fragment_too_large")

        if b"\x00" in old or b"\x00" in new:
            raise ValueError("invalid_fragment")

        start = original.find(old)

        if start < 0:
            raise ValueError("fragment_not_found")

        if original.find(old, start + 1) >= 0:
            raise ValueError("ambiguous_fragment")

        end = start + len(old)

        resolved.append((start, end, new))

    resolved.sort(key=lambda item: item[0])

    for left, right in zip(resolved, resolved[1:]):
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
        raise ValueError("unchanged_source")

    if len(replacement) > MAX_FILE_BYTES:
        raise ValueError("replacement_too_large")

    try:
        text = replacement.decode("utf-8")
        tree = ast.parse(text, filename=path)
        compile(tree, path, "exec")
    except (SyntaxError, UnicodeError, ValueError):
        raise ValueError("invalid_python_replacement")

    if inventory(workspace) != expected_inventory:
        raise ValueError("workspace_changed")

    return {
        "version": 1,
        "kind": "localized_patch",
        "path": path,
        "before_sha256": expected,
        "after_sha256": sha256(replacement),
        "replacement": text,
        "edit_count": len(resolved),
        "execution_authorized": False,
    }
