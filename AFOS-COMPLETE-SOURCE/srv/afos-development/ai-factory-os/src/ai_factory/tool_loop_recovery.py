"""Bounded detection and durable accounting for repeated tool loops.

Detection is advisory. It never authorizes another provider request and it
never records raw commands, tool arguments, or provider output.
"""

from dataclasses import dataclass
import hashlib
import json
import re


MAX_REPEAT = 2
_TOOL_LOOP_MARKER = re.compile(r"tool\s+loop\s+detected", re.IGNORECASE)
_SYNTAX_MARKER = re.compile(r"\b(?:syntaxerror|indentationerror)\b", re.IGNORECASE)
_CALL_TYPES = {"command_execution", "mcp_tool_call", "tool_call"}
_PROGRESS_TYPES = {"file_change", "agent_message", "turn.completed"}


@dataclass(frozen=True)
class ToolLoopSignal:
    kind: str
    fingerprint: str


def _digest(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True,
                     separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()


def _item_signature(item):
    if not isinstance(item, dict):
        return None
    selected = {}
    for key in ("type", "name", "tool", "command", "input", "arguments", "args"):
        if key in item:
            selected[key] = item[key]
    if not selected or selected.get("type") not in _CALL_TYPES:
        return None
    return _digest(selected)


def _failed_call(item):
    if not isinstance(item, dict):
        return False
    status = str(item.get("status", "")).casefold()
    if status in {"failed", "error", "errored"}:
        return True
    exit_code = item.get("exit_code")
    return type(exit_code) is int and exit_code != 0


def _signal(kind, fingerprint):
    return ToolLoopSignal(kind=kind, fingerprint=fingerprint)


def detect_tool_loop(raw, provider_message=""):
    """Detect repeated completed tool failures, not lifecycle duplicates."""
    text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw or "")
    provider_text = str(provider_message or "").strip()

    if provider_text.casefold() == "tool_loop_detected":
        return _signal("provider_tool_loop", "provider_tool_loop")

    if _TOOL_LOOP_MARKER.fullmatch(provider_text):
        return _signal("provider_tool_loop", "provider_tool_loop")

    previous_call = None
    repeats = 0
    completed_ids = set()
    candidate = None

    for line in text.splitlines():
        try:
            event = json.loads(line)
        except (TypeError, ValueError, UnicodeError, RecursionError):
            continue

        if not isinstance(event, dict):
            continue

        if event.get("type") == "turn.completed":
            candidate = None
            previous_call = None
            repeats = 0
            continue

        if event.get("type") != "item.completed":
            continue

        item = event.get("item")
        if not isinstance(item, dict):
            continue

        item_id = item.get("id")
        if isinstance(item_id, str) and item_id:
            if item_id in completed_ids:
                continue
            completed_ids.add(item_id)

        if item.get("type") == "file_change":
            previous_call = None
            repeats = 0
            candidate = None
            continue

        signature = _item_signature(item)
        if signature is None:
            continue

        if not _failed_call(item):
            previous_call = None
            repeats = 0
            candidate = None
            continue

        if signature == previous_call:
            repeats += 1
        else:
            previous_call = signature
            repeats = 1
            candidate = None

        if repeats >= MAX_REPEAT:
            candidate = _signal("repeated_command_failure", signature)

    return candidate


def observe_tool_loop(store, task_id, signal):
    """Persist the bounded repeat count without touching API budget state."""
    if not isinstance(signal, ToolLoopSignal):
        raise ValueError("invalid_tool_loop_signal")
    key = "tool_loop:" + str(task_id)
    with store.tx() as c:
        raw = store.value(c, key, "")
        try:
            previous = json.loads(raw) if raw else {}
        except (TypeError, ValueError, RecursionError):
            previous = {}
        count = (
            int(previous.get("count", 0)) + 1
            if previous.get("fingerprint") == signal.fingerprint
            else 1
        )
        state = {
            "kind": signal.kind,
            "fingerprint": signal.fingerprint,
            "count": min(count, MAX_REPEAT),
        }
        store.put(c, key, json.dumps(state, sort_keys=True, separators=(",", ":")))
        store.event(
            c,
            task_id,
            "tool_loop_recovery",
            json.dumps(
                {"kind": signal.kind, "count": min(count, MAX_REPEAT)},
                sort_keys=True,
                separators=(",", ":"),
            ),
        )
    return min(count, MAX_REPEAT)
