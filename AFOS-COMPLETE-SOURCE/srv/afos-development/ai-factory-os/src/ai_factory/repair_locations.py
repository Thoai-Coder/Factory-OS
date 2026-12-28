"""Bounded source localization from trusted snapshots."""

import difflib
import hashlib
from pathlib import Path

from .direct_patch import validate_source_path
from .patch_promotion import digest_inventory
from .workspace import inventory


MAX_SOURCE_BYTES = 262144
MAX_SOURCE_LINES = 4000


def read_source(root, path, expected):
    target = Path(root) / path

    if target.is_symlink() or not target.is_file():
        raise ValueError("repair_source_invalid")

    if target.stat().st_size > MAX_SOURCE_BYTES:
        raise ValueError("repair_source_too_large")

    raw = target.read_bytes()

    if len(raw) > MAX_SOURCE_BYTES:
        raise ValueError("repair_source_too_large")

    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("repair_source_hash_mismatch")

    lines = raw.decode("utf-8").splitlines()

    if len(lines) > MAX_SOURCE_LINES:
        raise ValueError("repair_source_line_limit")

    return lines


def locate_changes(
    workspace,
    snapshot,
    *,
    baseline,
    current,
    allowed_paths,
    checkpoint,
):
    if digest_inventory(current) != checkpoint:
        raise ValueError("repair_checkpoint_mismatch")

    if inventory(workspace) != current:
        raise ValueError("repair_workspace_changed")

    if inventory(snapshot) != baseline:
        raise ValueError("repair_snapshot_changed")

    allowed = frozenset(allowed_paths)

    if not set(baseline) <= set(current):
        raise ValueError("repair_file_removed")

    changed = {
        path for path in baseline
        if baseline[path] != current[path]
    }

    if not changed <= allowed:
        raise ValueError("repair_scope_denied")

    if len(changed) > 4:
        raise ValueError("repair_file_limit")

    locations = {}

    for path in sorted(changed):
        validate_source_path(path)

        old = read_source(
            snapshot, path, baseline[path]
        )

        new = read_source(
            workspace, path, current[path]
        )

        if not new:
            raise ValueError("repair_empty_source")

        matcher = difflib.SequenceMatcher(
            None, old, new, autojunk=True
        )

        lines = []

        for tag, _, _, start, end in (
            matcher.get_opcodes()
        ):
            if tag == "equal":
                continue

            for index in {
                start + 1,
                max(start + 1, end),
            }:
                line = min(
                    max(index, 1),
                    len(new),
                )

                if line not in lines:
                    lines.append(line)

        if len(lines) > 4:
            raise ValueError(
                "repair_location_limit"
            )

        if lines:
            locations[path] = {
                "lines": sorted(lines)
            }

    if inventory(workspace) != current:
        raise ValueError("repair_workspace_changed")

    if inventory(snapshot) != baseline:
        raise ValueError("repair_snapshot_changed")

    return locations
