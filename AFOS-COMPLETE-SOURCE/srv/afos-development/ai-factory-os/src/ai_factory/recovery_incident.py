"""Persistent incident binding for automatic task recovery."""

import json
import re

from .recovery_tasks import RESUMABLE_REASONS

GENERATION = "api_recovery:generation"
PREFIX = "api_recovery:task_incident:"


def valid_generation(value):
    return (
        isinstance(value, str)
        and re.fullmatch(r"[a-f0-9]{32}", value) is not None
    )


def valid_task_id(task_id):
    return type(task_id) is int and task_id > 0


def bind_task_incident(store, conn, task_id, reason):
    if not valid_task_id(task_id):
        return False

    if not isinstance(reason, str):
        return False

    if reason not in RESUMABLE_REASONS:
        return False

    if not store.api_blocked(conn, store.clock()):
        return False

    generation = store.value(conn, GENERATION, "")

    if not valid_generation(generation):
        return False

    row = conn.execute(
        "SELECT status, desired FROM tasks WHERE id=?",
        (task_id,),
    ).fetchone()

    if row is None:
        return False

    if row["status"] != "running" or row["desired"] != "":
        return False

    store.put(
        conn,
        PREFIX + str(task_id),
        json.dumps({
            "generation": generation,
            "reason": reason,
        }, sort_keys=True),
    )

    return True


def matches_incident(store, conn, task_id, reason, generation):
    if not valid_task_id(task_id):
        return False

    if not valid_generation(generation):
        return False

    if not isinstance(reason, str):
        return False

    if reason not in RESUMABLE_REASONS:
        return False

    raw = store.value(conn, PREFIX + str(task_id), "")

    if not isinstance(raw, str) or len(raw) > 1024:
        return False

    try:
        record = json.loads(raw)
    except (ValueError, TypeError):
        return False

    return record == {
        "generation": generation,
        "reason": reason,
    }


def clear_task_incident(store, conn, task_id):
    if not valid_task_id(task_id):
        return False

    store.put(conn, PREFIX + str(task_id), "")
    return True
