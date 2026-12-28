"""Conservative admission for automatic task recovery."""


def task_budget_available(
    conn, task_id, task_limit, daily_limit, now
):
    for value in (task_id, task_limit, daily_limit):
        if type(value) is not int or value <= 0:
            return False

    used = conn.execute(
        "SELECT COUNT(*) FROM api_requests "
        "WHERE task_id=?",
        (task_id,),
    ).fetchone()[0]

    if used >= task_limit:
        return False

    daily_used = conn.execute(
        "SELECT COUNT(*) FROM api_requests "
        "WHERE started>=?",
        (now-now%86400,),
    ).fetchone()[0]

    return daily_used < daily_limit


def standalone_task(conn, task_id):
    if type(task_id) is not int or task_id <= 0:
        return False

    node = conn.execute("""
        SELECT 1 FROM task_graph_nodes
        WHERE task_id=? OR parent_task_id=?
        LIMIT 1
    """, (task_id, task_id)).fetchone()

    if node is not None:
        return False

    dependency = conn.execute("""
        SELECT 1 FROM task_graph_dependencies
        WHERE task_id=? OR requires_task_id=?
        LIMIT 1
    """, (task_id, task_id)).fetchone()

    return dependency is None


def recovery_task_allowed(
    conn, task_id, task_limit, daily_limit, now
):
    return (
        standalone_task(conn, task_id)
        and task_budget_available(
            conn, task_id,
            task_limit, daily_limit, now
        )
    )
