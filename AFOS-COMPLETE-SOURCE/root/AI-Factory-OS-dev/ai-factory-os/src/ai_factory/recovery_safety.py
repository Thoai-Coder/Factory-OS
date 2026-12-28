"""Persistent recovery safety controls."""

SECURITY_REASONS = frozenset({
    "security_violation",
    "secret_export_denied",
    "source_export_denied",
    "isolation_unavailable",
    "workspace_integrity",
    "existing_tests_changed",
    "readonly_workspace_changed",
    "acceptance_scope_violation",
    "verification_mutated_workspace",
})

SECURITY_KEY = "recovery:security_blocked"


def record_security_failure(store, conn, task_id, reason):
    if not isinstance(reason, str):
        return False

    if reason not in SECURITY_REASONS:
        return False

    previous = store.value(conn, SECURITY_KEY, "")

    store.put(conn, SECURITY_KEY, 1)

    if previous != "1":
        store.event(
            conn,
            task_id,
            "security_violation",
            "Phat hien su co bao mat; khoa tu phuc hoi.",
            True,
        )

    return True


def recovery_locks(store, conn):
    return {
        "emergency_stop": store.value(
            conn, "recovery:emergency_stop", "1"
        ) != "0",

        "security_blocked": store.value(
            conn, SECURITY_KEY, "1"
        ) != "0",

        "approval_pending": (
            store.value(
                conn, "recovery:approval_pending", "1"
            ) != "0"
            or conn.execute(
                "SELECT 1 FROM tasks "
                "WHERE status='waiting_approval' LIMIT 1"
            ).fetchone() is not None
        ),
    }
