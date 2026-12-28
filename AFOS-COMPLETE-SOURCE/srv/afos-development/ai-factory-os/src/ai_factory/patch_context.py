"""Bounded AST-based source context for localized repairs."""

import ast
import json
from pathlib import Path

from .direct_patch import validate_source_path
from .localized_patch import MAX_FILE_BYTES, sha256
from .patch_security import assert_safe_export
from .workspace import inventory


MAX_CONTEXT_BYTES = 12000
MAX_SELECTIONS = 4
MAX_SYMBOL_LENGTH = 200
MAX_WINDOW_LINES = 40

FUNCTIONS = (
    ast.FunctionDef,
    ast.AsyncFunctionDef,
)


def collect_symbols(tree):
    symbols = []

    def visit(node, prefix=""):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.ClassDef,) + FUNCTIONS):
                name = (
                    prefix + "." + child.name
                    if prefix else child.name
                )

                if isinstance(child, FUNCTIONS):
                    start = min(
                        [child.lineno]
                        + [
                            item.lineno
                            for item in child.decorator_list
                        ]
                    )

                    symbols.append({
                        "name": name,
                        "start": start,
                        "end": child.end_lineno,
                    })

                visit(child, name)
            else:
                visit(child, prefix)

    visit(tree)

    return symbols


def extract_context(
    workspace,
    path,
    *,
    expected_inventory,
    allowed_paths,
    symbols=(),
    lines=(),
    budget=MAX_CONTEXT_BYTES,
    known_secrets=(),
):
    validate_source_path(path)

    if path not in frozenset(allowed_paths):
        raise ValueError("context_path_denied")

    if (
        type(budget) is not int
        or not 256 <= budget <= MAX_CONTEXT_BYTES
    ):
        raise ValueError("invalid_context_budget")

    if type(symbols) not in (tuple, list):
        raise ValueError("invalid_symbols")

    if type(lines) not in (tuple, list):
        raise ValueError("invalid_lines")

    if not 1 <= len(symbols) + len(lines) <= MAX_SELECTIONS:
        raise ValueError("context_selection_limit")

    for name in symbols:
        if (
            type(name) is not str
            or not 1 <= len(name) <= MAX_SYMBOL_LENGTH
            or not all(
                part.isidentifier()
                for part in name.split(".")
            )
        ):
            raise ValueError("invalid_symbol")

    workspace = Path(workspace)

    if inventory(workspace) != expected_inventory:
        raise ValueError("workspace_changed")

    expected = expected_inventory.get(path)

    if not expected:
        raise ValueError("source_not_in_baseline")

    target = workspace / path

    if target.is_symlink() or not target.is_file():
        raise ValueError("invalid_source_file")

    if target.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("source_too_large")

    raw = target.read_bytes()

    if len(raw) > MAX_FILE_BYTES:
        raise ValueError("source_too_large")

    if sha256(raw) != expected:
        raise ValueError("source_hash_mismatch")

    try:
        text = raw.decode("utf-8")
        tree = ast.parse(text, filename=path)
    except (SyntaxError, UnicodeError, ValueError):
        raise ValueError("invalid_python_source")

    source_lines = text.splitlines(keepends=True)
    available = collect_symbols(tree)
    selected = []

    for name in symbols:
        matches = [
            item for item in available
            if item["name"] == name
        ]

        if len(matches) != 1:
            raise ValueError("symbol_missing_or_ambiguous")

        selected.append(dict(matches[0]))

    for line in lines:
        if (
            type(line) is not int
            or not 1 <= line <= len(source_lines)
        ):
            raise ValueError("invalid_source_line")

        matches = [
            item for item in available
            if item["start"] <= line <= item["end"]
        ]

        if matches:
            matches.sort(
                key=lambda item: (
                    item["end"] - item["start"]
                )
            )

            item = dict(matches[0])

            if item["end"] - item["start"] + 1 > MAX_WINDOW_LINES:
                item["start"] = max(
                    item["start"], line - 19
                )
                item["end"] = min(
                    item["end"], line + 20
                )
                item["partial"] = True

            selected.append(item)

        else:
            selected.append({
                "name": None,
                "start": max(1, line - 19),
                "end": min(
                    len(source_lines), line + 20
                ),
                "partial": True,
            })

    unique = {}

    for item in selected:
        key = (item["start"], item["end"])
        unique[key] = item

    fragments = []

    for item in sorted(
        unique.values(),
        key=lambda value: (
            value["start"], value["end"]
        ),
    ):
        fragment = "".join(
            source_lines[
                item["start"] - 1:item["end"]
            ]
        )

        assert_safe_export(
            fragment,
            known_secrets=known_secrets,
        )

        fragments.append({
            **item,
            "source": fragment,
            "fragment_sha256": sha256(
                fragment.encode("utf-8")
            ),
        })

    result = {
        "version": 1,
        "path": path,
        "before_sha256": expected,
        "fragments": fragments,
        "execution_authorized": False,
    }

    wire = json.dumps(
        result,
        ensure_ascii=False,
        allow_nan=False,
    )

    if len(wire.encode("utf-8")) > budget:
        raise ValueError("context_budget_exceeded")

    assert_safe_export(
        wire,
        known_secrets=known_secrets,
    )

    if inventory(workspace) != expected_inventory:
        raise ValueError("workspace_changed")

    return result
