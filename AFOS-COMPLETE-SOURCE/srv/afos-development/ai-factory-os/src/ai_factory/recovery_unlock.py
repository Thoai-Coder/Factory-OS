"""Explicit recovery lock administration."""

LOCKS = {
    "emergency": "recovery:emergency_stop",
    "security": "recovery:security_blocked",
    "approval": "recovery:approval_pending",
}

CONFIRMATIONS = {
    "emergency": "CONFIRM_EMERGENCY_REVIEW",
    "security": "CONFIRM_SECURITY_REVIEW",
    "approval": "CONFIRM_APPROVAL_REVIEW",
}


def unlock_recovery(
    store,
    lock,
    *,
    confirmation="",
    authorized=False,
    reviewed=False,
):
    if authorized is not True:
        return False, "unauthorized"

    if reviewed is not True:
        return False, "review_required"

    if not isinstance(lock, str) or lock not in LOCKS:
        return False, "invalid_lock"

    if confirmation != CONFIRMATIONS[lock]:
        return False, "confirmation_required"

    with store.tx() as c:
        if store.value(c, "paused", "0") != "1":
            return False, "pause_required"

        if c.execute(
            "SELECT 1 FROM tasks "
            "WHERE status='running' LIMIT 1"
        ).fetchone():
            return False, "running_task"

        if c.execute(
            "SELECT 1 FROM tasks "
            "WHERE status='waiting_approval' LIMIT 1"
        ).fetchone():
            return False, "pending_approval"

        if c.execute(
            "SELECT 1 FROM api_requests "
            "WHERE status='reserved' LIMIT 1"
        ).fetchone():
            return False, "pending_api_request"

        key = LOCKS[lock]
        previous = store.value(c, key, "1")

        if previous == "0":
            return True, "already_unlocked"

        if previous != "1":
            return False, "invalid_lock_state"

        store.put(c, key, 0)

        store.event(
            c,
            None,
            "recovery_lock_reviewed",
            "Chu so huu da xac nhan ra soat khoa phuc hoi.",
            True,
        )

        return True, "unlocked"
