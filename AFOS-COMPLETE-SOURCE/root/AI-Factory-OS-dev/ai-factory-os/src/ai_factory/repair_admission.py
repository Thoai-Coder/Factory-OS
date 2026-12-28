"""Controller-side repair route admission."""

import os

from .feedback_store import load_feedback
from .patch_promotion import digest_inventory
from .patch_route import route_key
from .repair_locations import locate_changes
from .repair_router import select_route, task_permissions
from .workspace import inventory


def evaluate_route(
    controller,
    task,
    policy,
    workspace,
    original_tests,
):
    store = controller.store
    task_id = task["id"]

    permissions = task_permissions(store, task_id)

    if not any(permissions.values()):
        return "normal", "repair_route_disabled", {}

    def deny(reason):
        return "blocked", reason, {}

    if os.geteuid() == 0:
        return deny("root_execution_denied")

    if controller.stopping:
        return deny("operator_stop")

    if not store.may_continue(task_id):
        return deny("operator_stop")

    if task["kind"] != "work":
        return deny("repair_task_kind_denied")

    if store.setting(route_key(task_id)):
        return deny("repair_recovery_required")

    if store.setting(
        "verify_recovery:" + str(task_id)
    ):
        return deny("repair_recovery_required")

    if task["stale"] >= controller.cfg.max_no_progress:
        return deny("stagnant")

    if task["rotations"] >= controller.cfg.max_sessions:
        return deny("session_limit")

    if store.setting("paused") == "1":
        return deny("operator_stop")

    if not isinstance(policy, dict):
        return deny("repair_policy_missing")

    try:
        current = inventory(workspace)
        checkpoint = task["last_hash"]

        if digest_inventory(current) != checkpoint:
            return deny("repair_checkpoint_mismatch")

        if not controller._acceptance_scope_valid(
            policy, current
        ):
            return deny("repair_scope_invalid")

        protected = dict(original_tests)

        for row in store.read(
            "SELECT path,digest FROM protected_tests "
            "WHERE project_id=?",
            (task["project_id"],),
        ):
            if current.get(row["path"]) != row["digest"]:
                return deny("protected_tests_changed")

            protected[row["path"]] = row["digest"]

        if any(
            current.get(path) != digest
            for path, digest in protected.items()
        ):
            return deny("protected_tests_changed")

        feedback = load_feedback(
            store, task_id, checkpoint
        )

        if not feedback:
            return deny("repair_feedback_missing")

        baseline = policy["baseline_inventory"]
        locations = {}

        if permissions["batch_enabled"]:
            digest = digest_inventory(baseline)

            snapshot = (
                controller.workspace.snapshots / digest
            )

            locations = locate_changes(
                workspace,
                snapshot,
                baseline=baseline,
                current=current,
                allowed_paths=policy["allowed_paths"],
                checkpoint=checkpoint,
            )

        route, reason = select_route(
            **permissions,
            policy=policy,
            current=current,
            feedback=feedback,
            locations=locations,
            stopping=controller.stopping,
            pinned=bool(
                store.setting(route_key(task_id))
            ),
        )

        if inventory(workspace) != current:
            return deny("repair_workspace_changed")

        return route, reason, locations

    except (
        KeyError, TypeError, ValueError, OSError
    ):
        return deny("repair_admission_denied")


def observe_route(
    controller,
    task,
    policy,
    workspace,
    original_tests,
):
    """Record a decision without authorizing execution."""

    route, reason, _ = evaluate_route(
        controller,
        task,
        policy,
        workspace,
        original_tests,
    )

    with controller.store.tx() as conn:
        controller.store.put(
            conn,
            "repair_observed_route:" + str(task["id"]),
            route,
        )

        controller.store.put(
            conn,
            "repair_observed_reason:" + str(task["id"]),
            reason,
        )

    return route
