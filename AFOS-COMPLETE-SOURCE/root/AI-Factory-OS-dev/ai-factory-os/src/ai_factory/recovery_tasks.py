"""Resume only eligible API-blocked tasks.

The caller must hold the verified recovery transaction.
No independent authority to clear API gates.
"""

RESUMABLE_REASONS = frozenset({
    "auth",
    "quota",
    "balance",
    "rate_limit",
    "upstream",
    "network_or_response",
    "gateway_transport",
    "upstream_timeout",
    "model_unavailable",
})


def resume_eligible_tasks(
    store, conn, now, *,
    task_limit=None, daily_limit=None,
    incident_generation=None, require_incident=False
):
    if store.value(conn, "paused", "0") != "0":
        return []

    if store.api_blocked(conn, now):
        return []

    rows = conn.execute("""
        SELECT t.id, t.reason
        FROM tasks t
        JOIN projects p ON p.id=t.project_id
        WHERE p.active=1
          AND t.status='blocked'
          AND t.desired=''
          AND t.attempts>=0
          AND t.attempts<t.allowance
          AND t.parent IS NULL
          AND NOT EXISTS (
              SELECT 1 FROM tasks child
              WHERE child.parent=t.id
          )
        ORDER BY t.id
    """).fetchall()

    resumed = []

    for row in rows:
        if row["reason"] not in RESUMABLE_REASONS:
            continue

        if require_incident:
            from .recovery_incident import matches_incident
            if not matches_incident(
                store, conn, row["id"], row["reason"],
                incident_generation,
            ):
                continue

        if task_limit is not None or daily_limit is not None:
            from .recovery_task_budget import (
                recovery_task_allowed,
            )

            if not recovery_task_allowed(
                conn, row["id"],
                task_limit, daily_limit, now
            ):
                continue

        result = conn.execute("""
            UPDATE tasks
            SET status='queued',
                available=?,
                reason='api_recovered'
            WHERE id=?
              AND status='blocked'
              AND desired=''
              AND attempts<allowance
        """, (now, row["id"]))

        if result.rowcount != 1:
            continue

        store.event(
            conn,
            row["id"],
            "task_api_resumed",
            "Nhiem vu duoc dua lai vao hang doi.",
            True,
        )

        if require_incident:
            from .recovery_incident import clear_task_incident
            clear_task_incident(store, conn, row["id"])

        resumed.append(row["id"])

    return resumed
