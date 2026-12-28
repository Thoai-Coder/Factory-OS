"""Bounded reporting for durable completion records."""

import json
import re

from .completion_contract import stored_pass_is_valid


_MODES = {"real", "mock", "research", "readonly", "unknown"}
_LABELS = {
    "VERIFIED": "PASS", "MOCK": "MOCK", "REVIEW_REQUIRED": "REVIEW_REQUIRED",
    "INTERRUPTED": "INTERRUPTED", "FAILED": "FAIL", "UNKNOWN": "NOT_RUN",
}
_FIELDS = ("task_id", "session_id", "attempt", "execution_status",
           "verification_status", "status", "verification_mode", "evidence")


def bounded_evidence(status, value):
    """Allow only codes appropriate to the verdict, never worker prose."""
    if not isinstance(value, str):
        return ""
    if status == "VERIFIED" and re.fullmatch(r"unittest_passed=(?:[1-9][0-9]{0,4}|100000)", value):
        return value
    codes = {
        "MOCK": ("mock_fixture_only", "mock_fixture_unittest_passed=1"),
        "REVIEW_REQUIRED": ("mock_fixture_only", "research_report_exists",
                            "research_report_exists; factual review still required"),
        "FAILED": ("mock_fixture_failed", "mock_fixture_mismatch", "verification_failed",
                   "verification_mutated_workspace", "verification_timeout"),
        "INTERRUPTED": ("controller_crash", "controller_stop", "verification_timeout"),
    }
    return value if value in codes.get(status, ()) else ""


def _fields(source):
    fields = {key: source.get(key) for key in _FIELDS}
    if (any(type(fields[k]) is not str for k in _FIELDS if k not in ("task_id", "attempt", "evidence"))
            or type(fields["task_id"]) is not int or fields["task_id"] < 1
            or type(fields["attempt"]) is not int or fields["attempt"] < 0
            or not re.fullmatch("[0-9a-f]{32}", fields["session_id"])):
        return None
    status, mode = fields["status"], fields["verification_mode"]
    execution, verification = fields["execution_status"], fields["verification_status"]
    if (status not in _LABELS or mode not in _MODES
            or execution not in {"completed", "failed", "interrupted", "unknown"}):
        return None
    fields["evidence"] = bounded_evidence(status, fields["evidence"])
    if status in ("VERIFIED", "MOCK", "REVIEW_REQUIRED"):
        allowed = {"VERIFIED": {"real"}, "MOCK": {"mock"},
                   "REVIEW_REQUIRED": {"research", "readonly"}}
        if (mode not in allowed[status] or execution != "completed" or verification != "passed"
                or fields["attempt"] < 1 or (status == "VERIFIED" and not fields["evidence"])):
            return None
    elif status == "UNKNOWN":
        if verification not in ("missing", "stale", "not_run"):
            return None
    elif status == "INTERRUPTED":
        if execution != "interrupted" or verification != "not_run":
            return None
    elif verification not in ("failed", "missing", "not_run"):
        return None
    return fields


def event_fields(row):
    message = row.get("message")
    if not isinstance(message, str) or len(message) > 500:
        return None
    try:
        parsed = json.loads(message)
    except (ValueError, RecursionError):
        return None
    if not isinstance(parsed, dict):
        return None
    task_id = row.get("task_id")
    if "task_id" in parsed and (type(parsed["task_id"]) is not int or parsed["task_id"] != task_id):
        return None
    parsed["task_id"] = task_id
    fields = _fields(parsed)
    if fields is None or row.get("kind") != "task_completion_" + fields["status"].lower():
        return None
    return fields


def _format_fields(fields):
    return (
        f"Nhiệm vụ #{fields['task_id']} "
        f"| session {fields['session_id']} "
        f"| attempt {fields['attempt']} "
        f"| execution {fields['execution_status'].upper()} "
        f"| verification {_LABELS[fields['status']]} "
        f"| mode {fields['verification_mode'].upper()} "
        f"| evidence {fields['evidence'] or 'NONE'} "
        f"| status {fields['status']}"
    )


def format_event(row, *, store=None):
    fields = event_fields(row)
    if fields is None:
        return None
    if fields["status"] == "VERIFIED":
        # An event body alone is never evidence of a pass.
        if store is None or type(row.get("event_id")) is not int:
            return None
        if not store.read(
            "SELECT 1 FROM events e JOIN outbox o ON o.event_id=e.id "
            "WHERE e.id=? AND e.task_id=? AND e.kind=? AND e.message=?",
            (row["event_id"], fields["task_id"], row["kind"], row["message"]),
        ) or _task_fields(store, fields["task_id"]) != fields:
            return None
    return _format_fields(fields)


def _task_fields(store, task_id, conn=None):
    if type(task_id) is not int or task_id < 1:
        return None
    # Read one snapshot. A new attempt/session invalidates older results.
    sql = """SELECT t.attempts, t.status AS task_status, s.id AS latest_session,
                    s.ended, s.digest, c.*, r.message, r.public_key, r.signature,
                    (SELECT value FROM settings WHERE key='verification:ed25519') AS pin
             FROM tasks t
             LEFT JOIN sessions s ON s.rowid=(
                 SELECT rowid FROM sessions WHERE task_id=t.id AND attempt=t.attempts
                 ORDER BY rowid DESC LIMIT 1)
             LEFT JOIN task_completions c ON c.session_id=s.id
                 AND c.task_id=t.id AND c.attempt=t.attempts
             LEFT JOIN verification_receipts r ON r.session_id=c.session_id
             WHERE t.id=?"""
    rows = conn.execute(sql, (task_id,)).fetchall() if conn is not None else store.read(sql, (task_id,))
    if not rows:
        return None
    row = dict(rows[0])
    if row["session_id"] is None:
        session = row["latest_session"]
        if session is not None and (type(session) is not str or not re.fullmatch("[0-9a-f]{32}", session)):
            return None
        return dict(task_id=task_id, session_id=session or "NONE",
                    attempt=row["attempts"], execution_status="unknown",
                    status="UNKNOWN", verification_mode="unknown", evidence="")
    fields = _fields(row)
    if fields is None:
        return None
    if fields["status"] == "VERIFIED" and (
        row["task_status"] != "succeeded" or row["ended"] is None
        or row["digest"] != row["candidate_digest"] or not stored_pass_is_valid(row)
    ):
        return None
    return fields


def task_report(store, task_id, conn=None):
    fields = _task_fields(store, task_id, conn)
    return _format_fields(fields) if fields else None
