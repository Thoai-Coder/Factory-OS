"""Durable, fail-closed ownership of the direct patch route."""


def route_key(task_id):
    if type(task_id) is not int or task_id < 1:
        raise ValueError("invalid_patch_task_id")

    return "direct_patch_route:" + str(task_id)


def pin_route(store, task_id):
    key = route_key(task_id)

    with store.tx() as conn:
        task = conn.execute(
            "SELECT status,desired FROM tasks WHERE id=?",
            (task_id,),
        ).fetchone()

        if (
            not task
            or task["status"] != "running"
            or task["desired"]
            or store.value(conn, "paused") == "1"
            or store.value(conn, "direct_patch_enabled") != "1"
            or store.value(
                conn,
                "direct_patch_export:" + str(task_id),
            ) != "1"
        ):
            return False

        existing = store.value(conn, key)

        if existing:
            return False

        store.put(conn, key, "direct_patch")

        store.event(
            conn,
            task_id,
            "direct_patch_route_pinned",
            "durable execution route",
        )

        return True


def route_pinned(store, task_id):
    # Unknown nonempty values also fail closed.
    return bool(store.setting(route_key(task_id)))


def block_reentry(store, task_id):
    if not route_pinned(store, task_id):
        return False

    store.finish(
        task_id,
        "blocked",
        "direct_patch_recovery_required",
    )

    return True


def pin_batch_route(store, task_id, checkpoint):
    """Claim a batch route atomically, without API calls."""

    key = route_key(task_id)

    if (
        not isinstance(checkpoint, str)
        or len(checkpoint) != 64
        or any(
            ch not in "0123456789abcdef"
            for ch in checkpoint
        )
    ):
        raise ValueError("invalid_batch_checkpoint")

    with store.tx() as conn:
        task = conn.execute(
            "SELECT status,desired,kind,last_hash "
            "FROM tasks WHERE id=?",
            (task_id,),
        ).fetchone()

        if (
            not task
            or task["status"] != "running"
            or task["desired"]
            or task["kind"] != "work"
            or task["last_hash"] != checkpoint
            or store.value(conn, "paused") == "1"
            or store.api_blocked(conn, store.clock())
            or store.value(
                conn, "batch_patch_enabled"
            ) != "1"
            or store.value(
                conn,
                "batch_patch_export:" + str(task_id),
            ) != "1"
            or store.value(
                conn,
                "verify_recovery:" + str(task_id),
            )
            or store.value(conn, key)
        ):
            return False

        store.put(conn, key, "batch_patch")

        store.event(
            conn,
            task_id,
            "batch_patch_route_pinned",
            "durable execution route",
        )

        return True
