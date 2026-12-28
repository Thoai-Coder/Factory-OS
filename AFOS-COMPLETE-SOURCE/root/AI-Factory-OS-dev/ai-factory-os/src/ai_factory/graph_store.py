"""Transactional persistence of recursive development tasks."""

import hashlib

from .task_graph import (
    GraphLimits,
    normalized,
    parse_decomposition
)


def persist_decomposition(
    store,
    parent_id,
    payload,
    *,
    allowance=2,
    limits=None
):
    """Atomically create child tasks and their dependencies.

    The development hierarchy is intentionally separate
    from the repair-task parent relationship.
    """

    limits = limits or GraphLimits()

    if type(allowance) is not int or not 1 <= allowance <= 10:
        raise ValueError("invalid_child_allowance")

    with store.tx() as c:
        parent = c.execute(
            "SELECT * FROM tasks WHERE id=?",
            (parent_id,)
        ).fetchone()

        if (
            parent is None
            or parent["kind"] != "work"
            or parent["parent"] is not None
            or parent["status"] not in ("queued", "running")
            or parent["desired"]
        ):
            raise ValueError("invalid_decomposition_parent")

        if store.value(c, "paused") == "1":
            raise ValueError("controller_paused")

        if not c.execute(
            "SELECT 1 FROM projects WHERE id=? AND active=1",
            (parent["project_id"],)
        ).fetchone():
            raise ValueError("inactive_project")

        if c.execute("""
            SELECT 1 FROM sessions
            WHERE task_id=? AND ended IS NULL
        """, (parent_id,)).fetchone():
            raise ValueError("open_worker_session")

        if c.execute("""
            SELECT 1 FROM task_graph_nodes
            WHERE parent_task_id=?
        """, (parent_id,)).fetchone():
            raise ValueError("already_decomposed")

        membership = c.execute("""
            SELECT root_task_id,depth
            FROM task_graph_nodes
            WHERE task_id=?
        """, (parent_id,)).fetchone()

        root_id = (
            membership["root_task_id"]
            if membership else parent_id
        )

        depth = (
            membership["depth"]
            if membership else 0
        )

        existing_nodes = 1 + c.execute("""
            SELECT count(*)
            FROM task_graph_nodes
            WHERE root_task_id=?
        """, (root_id,)).fetchone()[0]

        graph = parse_decomposition(
            payload,
            parent_objective=parent["objective"],
            parent_depth=depth,
            existing_nodes=existing_nodes,
            limits=limits
        )

        root = c.execute(
            "SELECT objective FROM tasks WHERE id=?",
            (root_id,)
        ).fetchone()

        existing_objectives = {
            normalized(root["objective"])
        }

        for row in c.execute("""
            SELECT raw_objective
            FROM task_graph_nodes
            WHERE root_task_id=?
        """, (root_id,)):
            existing_objectives.add(
                normalized(row["raw_objective"])
            )

        for node in graph.nodes:
            if normalized(node.objective) in existing_objectives:
                raise ValueError("duplicate_graph_objective")

        children = {}

        nodes = {
            node.key: node for node in graph.nodes
        }

        for key in graph.execution_order:
            node = nodes[key]

            fingerprint = hashlib.sha256(
                (
                    f"dag:{parent_id}:{key}:"
                    + normalized(node.objective)
                ).encode("utf-8")
            ).hexdigest()

            objective = (
                node.objective
                + "\nAcceptance criterion: "
                + node.acceptance
            )

            task_id = store.add_task(
                c,
                parent["project_id"],
                node.title,
                objective,
                "work",
                fingerprint,
                allowance
            )

            children[key] = task_id

            c.execute("""
                INSERT INTO task_graph_nodes(
                    task_id,parent_task_id,root_task_id,
                    depth,local_key,raw_objective,acceptance
                ) VALUES(?,?,?,?,?,?,?)
            """, (
                task_id,
                parent_id,
                root_id,
                graph.depth,
                key,
                node.objective,
                node.acceptance
            ))

        for node in graph.nodes:
            for dependency in node.depends_on:
                c.execute("""
                    INSERT INTO task_graph_dependencies(
                        task_id,requires_task_id
                    ) VALUES(?,?)
                """, (
                    children[node.key],
                    children[dependency]
                ))

        # Preserve the parent task identity and history.
        # The scheduler will not claim this task until
        # all direct children have succeeded.
        c.execute("""
            UPDATE tasks
            SET status='queued',
                reason='waiting_children',
                allowance=MAX(allowance,attempts+1),
                available=?
            WHERE id=?
        """, (
            store.clock(),
            parent_id
        ))

        store.event(
            c,
            parent_id,
            "task_decomposed",
            f"children={len(children)};depth={graph.depth}"
        )

        return children


GRAPH_WAIT_REASONS = (
    "graph_dependency_blocked",
    "graph_child_blocked"
)


def reconcile_graph(store):
    """Propagate blocked prerequisites and release recovered tasks.

    Never mark a task succeeded. Only the independent
    verification path may complete a task.
    """

    changed = 0

    with store.tx() as c:
        if store.value(c, "paused") == "1":
            return 0

        while True:
            updates = 0

            tasks = c.execute("""
                SELECT t.id,t.status,t.reason,t.desired,
                       t.attempts,t.allowance
                FROM tasks t
                JOIN projects p ON p.id=t.project_id
                WHERE p.active=1 AND (
                    EXISTS(
                        SELECT 1 FROM task_graph_nodes n
                        WHERE n.task_id=t.id
                           OR n.parent_task_id=t.id
                    )
                    OR EXISTS(
                        SELECT 1
                        FROM task_graph_dependencies d
                        WHERE d.task_id=t.id
                    )
                )
                ORDER BY t.id
            """).fetchall()

            for task in tasks:
                if task["desired"]:
                    continue

                prerequisites = [
                    row["status"] for row in c.execute("""
                        SELECT t.status
                        FROM task_graph_dependencies d
                        JOIN tasks t ON t.id=d.requires_task_id
                        WHERE d.task_id=?
                    """, (task["id"],))
                ]

                children = [
                    row["status"] for row in c.execute("""
                        SELECT t.status
                        FROM task_graph_nodes n
                        JOIN tasks t ON t.id=n.task_id
                        WHERE n.parent_task_id=?
                    """, (task["id"],))
                ]

                unavailable = {
                    "failed", "blocked", "cancelled"
                }

                reason = None

                if any(
                    s in unavailable for s in prerequisites
                ):
                    reason = "graph_dependency_blocked"

                elif any(
                    s in unavailable for s in children
                ):
                    reason = "graph_child_blocked"

                if (
                    reason
                    and task["status"] in ("queued", "api_wait")
                ):
                    c.execute("""
                        UPDATE tasks
                        SET status='blocked',reason=?
                        WHERE id=?
                    """, (reason, task["id"]))

                    store.event(
                        c, task["id"], "graph_blocked",
                        reason
                    )

                    updates += 1

                elif (
                    task["status"] == "blocked"
                    and task["reason"] in GRAPH_WAIT_REASONS
                    and not reason
                    and all(
                        s == "succeeded"
                        for s in prerequisites + children
                    )
                    and task["attempts"] < task["allowance"]
                ):
                    c.execute("""
                        UPDATE tasks
                        SET status='queued',
                            reason='graph_ready',
                            available=?
                        WHERE id=?
                    """, (
                        store.clock(),
                        task["id"]
                    ))

                    store.event(
                        c, task["id"], "graph_ready",
                        "verified dependencies completed"
                    )

                    updates += 1

            changed += updates

            if not updates:
                return changed


def task_elapsed_seconds(store, task):
    """Exclude dependency waiting without resetting task history."""

    started = task.get("started")

    if started is None:
        return 0

    now = store.clock()

    rows = store.read("""
        SELECT id,created
        FROM events
        WHERE task_id=? AND kind='task_decomposed'
        ORDER BY id LIMIT 1
    """, (task["id"],))

    waiting = 0

    if rows:
        split = rows[0]

        resumed = store.read("""
            SELECT created
            FROM events
            WHERE task_id=? AND kind='claimed' AND id>?
            ORDER BY id LIMIT 1
        """, (
            task["id"],
            split["id"]
        ))

        wait_start = max(started, split["created"])

        wait_end = min(
            now,
            resumed[0]["created"] if resumed else now
        )

        waiting = max(0, wait_end - wait_start)

    return max(0, now - started - waiting)


def apply_graph_operator_control(store, c, task_id, action):
    """Propagate explicit pause/cancel to development descendants."""

    if action not in ("pause", "cancel"):
        return

    descendants = c.execute("""
        WITH RECURSIVE branch(id) AS (
            SELECT task_id
            FROM task_graph_nodes
            WHERE parent_task_id=?

            UNION

            SELECT n.task_id
            FROM task_graph_nodes n
            JOIN branch b ON n.parent_task_id=b.id

            UNION

            SELECT t.id
            FROM tasks t
            JOIN branch b ON t.parent=b.id
        )
        SELECT t.id,t.status,t.desired
        FROM tasks t
        JOIN branch b ON t.id=b.id
    """, (task_id,)).fetchall()

    for row in descendants:
        if row["status"] in (
            "succeeded", "failed", "cancelled"
        ):
            continue

        if action == "pause":
            if (
                row["status"] == "running"
                and not row["desired"]
            ):
                c.execute("""
                    UPDATE tasks SET desired='pause'
                    WHERE id=?
                """, (row["id"],))

        else:
            if row["status"] == "running":
                c.execute("""
                    UPDATE tasks SET desired='cancel'
                    WHERE id=?
                """, (row["id"],))

            else:
                c.execute("""
                    UPDATE tasks
                    SET status='cancelled',
                        desired='',
                        reason='ancestor_cancelled'
                    WHERE id=?
                """, (row["id"],))

            store.event(
                c, row["id"],
                "graph_operator_cancel",
                "ancestor cancellation"
            )
