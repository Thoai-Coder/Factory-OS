"""Validate bounded source replacements without executing model output."""

import ast
import hashlib
import json
import re
from pathlib import Path, PurePosixPath

from .workspace import allowed, inventory

MAX_PATCH_BYTES = 32768
MAX_SOURCE_BYTES = 16384
DIGEST = re.compile(r"[a-f0-9]{64}")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def validate_source_path(value):
    if not isinstance(value, str):
        raise ValueError("invalid_patch_path")

    if not 1 <= len(value) <= 180:
        raise ValueError("invalid_patch_path")

    path = PurePosixPath(value)

    if (
        path.is_absolute()
        or str(path) != value
        or len(path.parts) < 2
        or path.parts[0] != "src"
        or path.suffix != ".py"
        or any(
            part in (".", "..")
            or not allowed(part)
            or not re.fullmatch(
                r"[A-Za-z0-9_.-]+", part
            )
            for part in path.parts
        )
    ):
        raise ValueError("patch_path_denied")

    return value


def prepare_patch(
    workspace,
    proposal,
    *,
    allowed_paths,
    expected_inventory,
):
    """Prepare one existing source-file replacement.

    No filesystem writes, subprocesses or API calls.
    The caller must independently authorize execution.
    """

    if not isinstance(proposal, dict):
        raise ValueError("invalid_patch")

    if set(proposal) != {
        "path",
        "before_sha256",
        "replacement",
    }:
        raise ValueError("invalid_patch_schema")

    try:
        wire = json.dumps(
            proposal,
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError):
        raise ValueError("invalid_patch_encoding") from None

    if len(wire) > MAX_PATCH_BYTES:
        raise ValueError("patch_too_large")

    name = validate_source_path(proposal["path"])

    if name not in allowed_paths:
        raise ValueError("patch_scope_denied")

    before_hash = proposal["before_sha256"]

    if (
        not isinstance(before_hash, str)
        or not DIGEST.fullmatch(before_hash)
    ):
        raise ValueError("invalid_patch_digest")

    workspace = Path(workspace)

    current = inventory(workspace)

    if current != expected_inventory:
        raise ValueError("patch_workspace_changed")

    if current.get(name) != before_hash:
        raise ValueError("patch_checkpoint_mismatch")

    target = workspace / name
    before = target.read_bytes()

    if sha256(before) != before_hash:
        raise ValueError("patch_source_changed")

    replacement = proposal["replacement"]

    if not isinstance(replacement, str):
        raise ValueError("invalid_patch_content")

    try:
        after = replacement.encode("utf-8")
    except UnicodeError:
        raise ValueError("invalid_patch_encoding") from None

    if (
        not after
        or len(after) > MAX_SOURCE_BYTES
        or len(before) > MAX_SOURCE_BYTES
        or b"\x00" in after
    ):
        raise ValueError("patch_source_limit")

    if after == before:
        raise ValueError("patch_no_change")

    try:
        ast.parse(replacement, filename=name)
        compile(
            replacement,
            name,
            "exec",
            dont_inherit=True,
        )
    except (SyntaxError, ValueError, RecursionError):
        raise ValueError("patch_invalid_python") from None

    if inventory(workspace) != current:
        raise ValueError("patch_workspace_changed")

    return {
        "version": 1,
        "path": name,
        "before_sha256": before_hash,
        "after_sha256": sha256(after),
        "replacement": replacement,
        "execution_authorized": False,
    }
