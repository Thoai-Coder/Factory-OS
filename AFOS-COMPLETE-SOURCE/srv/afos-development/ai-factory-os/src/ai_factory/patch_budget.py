"""Persistent direct-patch request admission policy."""

DIRECT_PATCH_REQUEST_LIMIT = 4


def denial(conn, cfg, task, session):
    if type(task) is not int or task <= 0:
        return "patch_task_required"

    if not isinstance(session, str) or not session:
        return "patch_session_required"

    rows = conn.execute(
        "SELECT id FROM sessions "
        "WHERE id=? AND task_id=? AND ended IS NULL",
        (session, task),
    ).fetchone()

    if not rows:
        return "session_closed"

    total = conn.execute(
        "SELECT count(*) FROM api_requests "
        "WHERE task_id=? AND purpose='direct_patch'",
        (task,),
    ).fetchone()[0]

    if total >= DIRECT_PATCH_REQUEST_LIMIT:
        return "patch_request_limit"

    requests = list(conn.execute(
        "SELECT input_tokens, output_tokens "
        "FROM api_requests WHERE session_id=?",
        (session,),
    ))

    if len(requests) >= cfg.max_requests_per_session:
        return "session_request_limit"

    for row in requests:
        if (
            type(row[0]) is int
            and row[0] + max(0, row[1] or 0)
            >= cfg.context_rotate_token_limit
        ):
            return "session_context_limit"

    return None
