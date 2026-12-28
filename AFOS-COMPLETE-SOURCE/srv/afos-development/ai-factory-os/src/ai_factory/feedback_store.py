"""Checkpoint-bound verifier feedback persistence."""

import hashlib
import json
import re

MAX_RECORD_BYTES = 8192

DIGEST = re.compile(r"[a-f0-9]{64}")

CATEGORIES = {
    "verification_failed",
    "verifier_execution_failed",
    "verifier_interrupted",
    "test_count_mismatch",
    "mixed_test_failures",
    "assertion",
    "syntax",
    "runtime",
    "dependency",
    "environment",
    "unknown",
    "timeout",
    "cancelled",
    "interrupted",
    "output_limit",
    "operator_stop",
}


def feedback_key(task_id):
    if type(task_id) is not int or task_id <= 0:
        raise ValueError("invalid_feedback_task")

    return "structured_verifier_feedback:" + str(task_id)


def valid_digest(value):
    return (
        isinstance(value, str)
        and DIGEST.fullmatch(value) is not None
    )


def normalize_report(report):
    """Retain only bounded, explicitly permitted metadata."""

    if not isinstance(report, dict):
        raise ValueError("invalid_feedback_report")

    if report.get("version") != 1:
        raise ValueError("invalid_feedback_version")

    category = report.get("category")

    if not isinstance(category, str) or category not in CATEGORIES:
        raise ValueError("invalid_feedback_category")

    result = {
        "version": 1,
        "category": category,
    }

    for key in ("tests_run", "expected_tests"):
        value = report.get(key)

        if value is not None and (
            type(value) is not int
            or not 0 <= value <= 1000000
        ):
            raise ValueError("invalid_feedback_count")

        result[key] = value

    failures = report.get("failures")

    if not isinstance(failures, list) or len(failures) > 8:
        raise ValueError("invalid_feedback_failures")

    # Persist only safe classifications in this initial layer.
    # File and test identifiers require workspace validation.
    result["failures"] = []

    for failure in failures:
        if not isinstance(failure, dict):
            raise ValueError("invalid_feedback_failure")

        kind = failure.get("kind")
        classification = failure.get("category")

        if kind not in ("FAIL", "ERROR"):
            raise ValueError("invalid_feedback_kind")

        if (
            not isinstance(classification, str)
            or classification not in CATEGORIES
        ):
            raise ValueError("invalid_feedback_classification")

        result["failures"].append({
            "kind": kind,
            "category": classification,
        })

    fingerprint = report.get("fingerprint")

    if not valid_digest(fingerprint):
        raise ValueError("invalid_feedback_fingerprint")

    result["fingerprint"] = fingerprint

    return result


def save_feedback(
    store, conn, task_id, session_id, checkpoint, report
):
    """Write within the caller's existing transaction."""

    key = feedback_key(task_id)

    if not valid_digest(checkpoint):
        raise ValueError("invalid_feedback_checkpoint")

    row = conn.execute(
        """
        SELECT 1
        FROM checkpoints c
        JOIN sessions s ON s.id = c.session_id
        JOIN tasks t ON t.id = c.task_id
        WHERE c.task_id = ?
          AND c.session_id = ?
          AND c.digest = ?
          AND s.task_id = c.task_id
          AND s.digest = c.digest
          AND s.ended IS NOT NULL
          AND t.last_hash = c.digest
          AND t.status = 'running'
        """,
        (task_id, session_id, checkpoint),
    ).fetchone()

    if row is None:
        raise ValueError("feedback_checkpoint_not_found")

    record = {
        "version": 1,
        "task_id": task_id,
        "session_id": session_id,
        "checkpoint": checkpoint,
        "created_at": store.clock(),
        "report": normalize_report(report),
    }

    payload = json.dumps(
        record,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )

    if len(payload.encode("utf-8")) > MAX_RECORD_BYTES:
        raise ValueError("feedback_record_too_large")

    store.put(conn, key, payload)


def clear_feedback(conn, task_id):
    conn.execute(
        "DELETE FROM settings WHERE key=?",
        (feedback_key(task_id),),
    )


def load_feedback(store, task_id, checkpoint):
    """Reject malformed, stale or cross-task feedback."""

    if not valid_digest(checkpoint):
        return None

    rows = store.read(
        """
        SELECT f.value, t.last_hash
        FROM settings f
        JOIN tasks t ON t.id = ?
        WHERE f.key = ?
          AND t.last_hash = ?
        """,
        (task_id, feedback_key(task_id), checkpoint),
    )

    if not rows:
        return None

    raw = rows[0]["value"]

    if len(raw.encode("utf-8")) > MAX_RECORD_BYTES:
        return None

    try:
        record = json.loads(raw)

        if not isinstance(record, dict):
            return None

        if (
            record.get("version") != 1
            or record.get("task_id") != task_id
            or record.get("checkpoint") != checkpoint
            or not isinstance(record.get("session_id"), str)
        ):
            return None

        report = normalize_report(record["report"])

        if report != record["report"]:
            return None

        valid = store.read(
            """
            SELECT 1
            FROM checkpoints c
            JOIN sessions s ON s.id = c.session_id
            JOIN tasks t ON t.id = c.task_id
            WHERE c.task_id = ?
              AND c.session_id = ?
              AND c.digest = ?
              AND s.task_id = c.task_id
              AND s.digest = c.digest
              AND s.ended IS NOT NULL
              AND t.last_hash = c.digest
            """,
            (task_id, record["session_id"], checkpoint),
        )

        if not valid:
            return None

        return report

    except (ValueError, TypeError, KeyError):
        return None
