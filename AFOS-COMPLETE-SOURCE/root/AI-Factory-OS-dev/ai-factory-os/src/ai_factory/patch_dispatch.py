"""Fail-closed admission for controller-managed direct patches."""

import json
import os

from .direct_patch import validate_source_path
from .failure_classifier import classify_failure
from .feedback_store import load_feedback
from .patch_promotion import digest_inventory
from .workspace import inventory


def admission(controller, task, policy, workspace):
    store = controller.store
    task_id = task["id"]

    if os.geteuid() == 0:
        return None

    if controller.stopping:
        return None

    if store.setting("direct_patch_enabled") != "1":
        return None

    if store.setting(
        "direct_patch_export:" + str(task_id)
    ) != "1":
        return None

    if task["kind"] != "work" or policy is None:
        return None

    if not store.may_continue(task_id):
        return None

    if store.setting("verify_recovery:" + str(task_id)):
        return None

    if task["rotations"] >= controller.cfg.max_sessions:
        return None

    if task["stale"] >= controller.cfg.max_no_progress:
        return None

    checkpoint = task["last_hash"]
    current = inventory(workspace)

    if digest_inventory(current) != checkpoint:
        return None

    if not controller._acceptance_scope_valid(
        policy, current
    ):
        return None

    protected = store.read(
        "SELECT path,digest FROM protected_tests "
        "WHERE project_id=?",
        (task["project_id"],),
    )

    if any(
        current.get(row["path"]) != row["digest"]
        for row in protected
    ):
        return None

    feedback = load_feedback(
        store, task_id, checkpoint
    )

    decision = classify_failure(
        "verification_failed", feedback
    )

    if not decision["model_candidate"]:
        return None

    count = policy["expected_tests"]

    if feedback["expected_tests"] != count:
        return None

    paths = set()

    for name in policy["allowed_paths"]:
        if not name.startswith("src/"):
            continue

        validate_source_path(name)

        if name not in current:
            return None

        paths.add(name)

    if not paths:
        return None

    return {
        "task_id": task_id,
        "project_id": task["project_id"],
        "checkpoint": checkpoint,
        "allowed_paths": frozenset(paths),
        "expected_tests": count,
        "expected_inventory": current,
    }


def dispatch(controller, task, policy, workspace, provider):
    """Execute one authorized repair under the controller lock.

    None means the repair route was not selected.
    A selected route must never silently fall back to Codex.
    """

    from .patch_coordinator import PatchCoordinator
    from .patch_transaction_bridge import PatchTransactionBridge
    from .patch_verifier import IndependentPatchVerifier

    options = admission(
        controller, task, policy, workspace
    )

    if options is None:
        return None

    store = controller.store
    task_id = options["task_id"]

    def may_continue():
        return (
            not controller.stopping
            and store.may_continue(task_id)
        )

    from .patch_route import pin_route

    if not pin_route(store, task_id):
        return {
            "status": "deferred",
            "reason": "direct_patch_route_denied",
            "fallback_allowed": False,
        }

    session = store.new_session(task_id)

    if session is None:
        return {
            "status": "deferred",
            "reason": "operator_stop",
            "fallback_allowed": False,
        }

    baseline = options["expected_inventory"]
    checkpoint = options["checkpoint"]
    expected = options["expected_tests"]

    from .patch_security import assert_safe_export
    from .provider import ProviderError

    try:
        assert_safe_export(
            task["objective"],
            known_secrets=(
                getattr(provider, "key", None),
                getattr(provider, "api_key", None),
            ),
        )
    except ProviderError:
        store.session_end(
            task_id, session,
            "context_rotate", checkpoint, "",
        )
        return {
            "status": "deferred",
            "reason": "secret_export_denied",
            "fallback_allowed": False,
        }

    objective = json.dumps(
        {
            "objective": task["objective"],
            "instruction": (
                "Repair authorized Python source only. "
                "Preserve all tests and other files."
            ),
        },
        ensure_ascii=False,
    )

    coordinator = PatchCoordinator(
        store, provider, controller.workspace
    )

    result = coordinator.run(
        task_id=task_id,
        project_id=options["project_id"],
        session_id=session,
        checkpoint=checkpoint,
        allowed_paths=options["allowed_paths"],
        expected_tests=expected,
        objective=objective,
        source_export_authorized=True,
    )

    if result["status"] != "verified":
        if inventory(workspace) != baseline:
            raise RuntimeError("patch_original_mutated")

        store.session_end(
            task_id,
            session,
            "context_rotate",
            checkpoint,
            "",
        )

        return {
            **result,
            "fallback_allowed": False,
        }

    from .patch_cleanup import cleanup_candidate

    candidate = result["candidate"]

    try:
        if not may_continue():
            store.session_end(
                task_id,
                session,
                "operator_stop",
                checkpoint,
                "",
            )

            return {
                "status": "deferred",
                "reason": "operator_stop",
                "fallback_allowed": False,
            }

        from pathlib import Path

        candidate_inventory = inventory(
            Path(result["candidate"])
        )

        if not controller._acceptance_scope_valid(
            policy, candidate_inventory
        ):
            if inventory(workspace) != baseline:
                raise RuntimeError("patch_original_mutated")

            store.session_end(
                task_id, session,
                "context_rotate", checkpoint, "",
            )

            return {
                "status": "deferred",
                "reason": "precommit_scope_denied",
                "fallback_allowed": False,
            }

        verifier = IndependentPatchVerifier(
            expected_tests=expected,
            may_continue=may_continue,
        )

        bridge = PatchTransactionBridge(
            store, controller.workspace
        )

        promoted = bridge.promote(
            task_id=task_id,
            project_id=options["project_id"],
            session_id=session,
            candidate=result["candidate"],
            expected_inventory=baseline,
            allowed_paths=options["allowed_paths"],
            expected_tests=expected,
            verifier=verifier,
            may_continue=may_continue,
        )

        current = inventory(workspace)

        if not controller._acceptance_scope_valid(
            policy, current
        ):
            raise RuntimeError("patch_final_scope_invalid")

        digest = digest_inventory(current)

        if (
            promoted.get("sqlite_committed") is not True
            or store.task(task_id)["last_hash"] != digest
        ):
            raise RuntimeError("patch_commit_not_confirmed")

        # PatchCommit may update the checkpoint, but task
        # completion remains the controller's responsibility.
        return {
            "status": "verified",
            "reason": "direct_patch_verified",
            "session_id": session,
            "checkpoint": digest,
            "evidence": "unittest_passed=" + str(expected),
            "fallback_allowed": False,
            "task_completed": False,
        }

    finally:
        cleanup_candidate(store.root, candidate)
