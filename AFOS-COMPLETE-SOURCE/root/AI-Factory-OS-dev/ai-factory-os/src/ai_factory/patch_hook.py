"""Controller integration for explicitly authorized repairs."""

from .patch_dispatch import dispatch
from .patch_promotion import digest_inventory
from .workspace import inventory


def route_enabled(store, task_id):
    return (
        store.setting("direct_patch_enabled") == "1"
        and store.setting(
            "direct_patch_export:" + str(task_id)
        ) == "1"
    )


def handle_failure(
    controller,
    task,
    policy,
    workspace,
    original_tests,
):
    """Return True when the repair route owns the outcome."""

    store = controller.store
    task_id = task["id"]

    if store.setting("repair_shadow_enabled") == "1":
        from .repair_admission import observe_route

        observe_route(
            controller, task, policy,
            workspace, original_tests,
        )

    if store.setting("batch_execution_enabled") == "1":
        from .batch_dispatch import dispatch_batch

        if dispatch_batch(
            controller, task, policy,
            workspace, original_tests,
        ):
            return True

    if not route_enabled(store, task_id):
        return False

    if controller.stopping or not store.may_continue(task_id):
        store.finish(
            task_id, "paused", "operator_stop"
        )
        return True

    # Once selected, this route cannot silently
    # fall back to the general Codex worker.
    if task["stale"] >= controller.cfg.max_no_progress:
        store.finish(
            task_id, "blocked", "stagnant"
        )
        return True

    if task["rotations"] >= controller.cfg.max_sessions:
        store.finish(
            task_id, "blocked", "session_limit"
        )
        return True

    baseline = inventory(workspace)

    if any(
        baseline.get(name) != digest
        for name, digest in original_tests.items()
    ):
        store.finish(
            task_id,
            "blocked",
            "existing_tests_changed",
        )
        return True

    result = dispatch(
        controller,
        task,
        policy,
        workspace,
        controller.runner.provider,
    )

    if result is None:
        store.finish(
            task_id,
            "blocked",
            "direct_patch_not_eligible",
        )
        return True

    if result.get("fallback_allowed") is not False:
        raise RuntimeError(
            "patch_fallback_policy_invalid"
        )

    if controller.stopping or not store.may_continue(task_id):
        store.finish(
            task_id, "paused", "operator_stop"
        )
        return True

    if result.get("status") != "verified":
        if inventory(workspace) != baseline:
            raise RuntimeError(
                "patch_original_mutated"
            )

        # Conservative first integration:
        # no automatic Codex fallback or paid retry.
        store.finish(
            task_id,
            "blocked",
            "direct_patch_deferred",
        )
        return True

    current = inventory(workspace)

    if any(
        current.get(name) != digest
        for name, digest in original_tests.items()
    ):
        raise RuntimeError(
            "patch_protected_tests_changed"
        )

    if not controller._acceptance_scope_valid(
        policy, current
    ):
        raise RuntimeError(
            "patch_final_scope_invalid"
        )

    required = (
        "unittest_passed="
        + str(policy["expected_tests"])
    )

    digest = digest_inventory(current)
    refreshed = store.task(task_id)

    if (
        result.get("evidence") != required
        or result.get("checkpoint") != digest
        or refreshed["last_hash"] != digest
    ):
        raise RuntimeError(
            "patch_final_evidence_invalid"
        )

    # Missing schema cannot be treated as acceptance.
    # Read-only guard: do not create or fabricate evidence.
    schema = store.read(
        "SELECT 1 FROM sqlite_master "
        "WHERE type='table' AND name='patch_commits'"
    )

    if not schema:
        raise RuntimeError("patch_commit_missing")

    rows = store.read(
        "SELECT 1 FROM patch_commits "
        "WHERE task_id=? AND session_id=? "
        "AND after_digest=? "
        "AND state='committed'",
        (
            task_id,
            result["session_id"],
            digest,
        ),
    )

    if not rows:
        raise RuntimeError(
            "patch_commit_missing"
        )

    evidence = store.read(
        "SELECT 1 FROM checkpoints "
        "WHERE task_id=? AND session_id=? "
        "AND digest=? AND evidence=?",
        (
            task_id,
            result["session_id"],
            digest,
            required,
        ),
    )

    if not evidence:
        raise RuntimeError(
            "patch_checkpoint_evidence_missing"
        )

    accepted = {
        name: value
        for name, value in current.items()
        if name.startswith("tests/")
        and name.endswith(".py")
    }

    # PatchCommit has already closed the session.
    # Never call session_end again here.
    store.finish(
        task_id,
        "succeeded",
        required,
        "verified direct patch; " + required,
        tests=accepted,
    )

    with store.tx() as conn:
        store.put(conn, "api_failures", 0)

    return True
