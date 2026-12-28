"""Explicitly authorized controller batch execution."""

from .batch_coordinator import BatchCoordinator
from .provider import ProviderError
from .patch_security import safe_category, apply_provider_failure
from .patch_route import pin_batch_route
from .patch_scope import build_repair_scope
from .patch_promotion import digest_inventory
from .repair_admission import evaluate_route
from .workspace import inventory


def dispatch_batch(
    controller, task, policy, workspace, original_tests
):
    store = controller.store
    task_id = task["id"]

    if store.setting("batch_execution_enabled") != "1":
        return False

    if (
        store.setting("batch_patch_enabled") != "1"
        or store.setting(
            "batch_patch_export:" + str(task_id)
        ) != "1"
    ):
        return False

    task = store.task(task_id)

    route, reason, locations = evaluate_route(
        controller, task, policy, workspace,
        original_tests,
    )

    if route == "direct":
        return False

    if route != "batch":
        store.finish(task_id, "blocked", reason)
        return True

    before = inventory(workspace)
    checkpoint = task["last_hash"]

    protected = dict(original_tests)

    for row in store.read(
        "SELECT path,digest FROM protected_tests "
        "WHERE project_id=?",
        (task["project_id"],),
    ):
        protected[row["path"]] = row["digest"]

    scope = build_repair_scope(
        trusted_baseline=policy["baseline_inventory"],
        current_inventory=before,
        protected_tests=protected,
        allowed_paths=policy["allowed_paths"],
    )

    if controller.stopping:
        store.finish(
            task_id, "paused", "operator_stop"
        )
        return True

    if not pin_batch_route(
        store, task_id, checkpoint
    ):
        store.finish(
            task_id, "blocked", "batch_route_denied"
        )
        return True

    session = store.new_session(task_id)

    if not session:
        store.finish(
            task_id, "paused", "operator_stop"
        )
        return True

    coordinator = BatchCoordinator(
        store,
        controller.runner.provider,
        controller.workspace,
    )

    # Unexpected exceptions intentionally propagate.
    # The durable route prevents automatic fallback.
    provider = controller.runner.provider
    known_secrets = tuple(
        value for value in (
            getattr(provider, "key", None),
            getattr(provider, "api_key", None),
        )
        if isinstance(value, str) and value
    )
    try:
        result = coordinator.run(
        task_id=task_id,
        project_id=task["project_id"],
        session_id=session,
        checkpoint=checkpoint,
        scope=scope,
        locations=locations,
        objective=task["objective"],
        expected_tests=policy["expected_tests"],
        source_export_authorized=True,
        known_secrets=known_secrets,
        stopping=lambda: controller.stopping,
        )
    except ProviderError as exc:
        if inventory(workspace) != before:
            raise RuntimeError('batch_recovery_required')
        category = safe_category(exc)
        apply_provider_failure(store, controller.cfg, category)
        store.session_end(task_id, session, category, checkpoint, '')
        store.finish(task_id, 'blocked', category)
        return True
    except ValueError as exc:
        if str(exc) != 'operator_stop':
            raise
        if inventory(workspace) != before:
            raise RuntimeError('batch_recovery_required')
        store.session_end(task_id, session, 'operator_stop', checkpoint, '')
        store.finish(task_id, 'paused', 'operator_stop')
        return True

    if result.get("fallback_allowed") is not False:
        raise RuntimeError("batch_fallback_invalid")

    current = inventory(workspace)

    if result.get("status") != "committed":
        if current != before:
            raise RuntimeError(
                "batch_recovery_required"
            )

        if controller.stopping:
            store.session_end(
                task_id, session,
                "operator_stop", checkpoint, "",
            )
            store.finish(
                task_id, "paused", "operator_stop"
            )
            return True

        store.session_end(
            task_id, session,
            "verification_failed",
            checkpoint,
            "verification_failed",
        )

        store.finish(
            task_id, "blocked",
            "batch_verification_failed",
        )

        return True

    digest = digest_inventory(current)
    required = (
        "unittest_passed="
        + str(policy["expected_tests"])
    )

    if (
        result.get("checkpoint") != digest
        or store.task(task_id)["last_hash"] != digest
        or not controller._acceptance_scope_valid(
            policy, current
        )
        or any(
            current.get(path) != value
            for path, value in protected.items()
        )
    ):
        raise RuntimeError("batch_final_scope_invalid")

    evidence = store.read(
        "SELECT 1 FROM batch_commits b "
        "JOIN checkpoints c "
        "ON c.session_id=b.session_id "
        "AND c.task_id=b.task_id "
        "JOIN sessions s ON s.id=b.session_id "
        "WHERE b.task_id=? AND b.session_id=? "
        "AND b.project_id=? "
        "AND b.state='committed' "
        "AND b.after_digest=? "
        "AND c.digest=? AND c.evidence=? "
        "AND s.task_id=b.task_id "
        "AND s.ended IS NOT NULL "
        "AND s.reason='batch_patch_verified' "
        "AND s.digest=?",
        (
            task_id, session, task["project_id"],
            digest, digest, required, digest,
        ),
    )

    if len(evidence) != 1:
        raise RuntimeError(
            "batch_commit_evidence_missing"
        )

    if controller.stopping:
        store.finish(
            task_id, "paused", "operator_stop"
        )
        return True

    accepted = {
        path: value
        for path, value in current.items()
        if path.startswith("tests/")
        and path.endswith(".py")
    }

    store.finish(
        task_id,
        "succeeded",
        required,
        "verified batch patch; " + required,
        tests=accepted,
    )

    return True
