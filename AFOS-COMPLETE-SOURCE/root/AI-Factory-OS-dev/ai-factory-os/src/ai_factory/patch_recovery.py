"""Validate committed direct patches without model requests."""

import os

from .patch_commit import PatchCommit
from .patch_route import route_key
from .patch_promotion import digest_inventory
from .patch_verifier import IndependentPatchVerifier
from .workspace import inventory


def verify_committed_recovery(
    controller, task, policy
):
    store = controller.store
    task_id = task["id"]

    def denied(reason):
        return {
            "status": "blocked",
            "reason": reason,
            "fallback_allowed": False,
        }

    def may_continue():
        return (
            not controller.stopping
            and store.may_continue(task_id)
        )

    if os.geteuid() == 0:
        return denied("recovery_root_denied")

    if store.setting(route_key(task_id)) != "direct_patch":
        return denied("recovery_route_invalid")

    if policy is None:
        return denied("recovery_policy_missing")

    if not may_continue():
        return denied("operator_stop")

    fresh = store.task(task_id)

    if (
        not fresh
        or fresh["status"] != "running"
        or fresh["project_id"] != task["project_id"]
        or fresh["last_hash"] != task["last_hash"]
    ):
        return denied("recovery_task_changed")

    tables = store.read(
        "SELECT name FROM sqlite_master "
        "WHERE type='table' AND name='patch_commits'"
    )

    if not tables:
        return denied("recovery_commit_missing")

    rows = store.read(
        "SELECT * FROM patch_commits "
        "WHERE task_id=? AND state='committed' "
        "AND project_id=? AND after_digest=?",
        (
            task_id,
            task["project_id"],
            fresh["last_hash"],
        ),
    )

    if len(rows) != 1:
        return denied("recovery_commit_ambiguous")

    record = rows[0]
    expected = policy["expected_tests"]

    if (
        type(expected) is not int
        or expected < 1
        or record["expected_tests"] != expected
    ):
        return denied("recovery_test_count_invalid")

    try:
        commits = PatchCommit(
            store, controller.workspace
        )

        if commits.recovery_action(
            record["session_id"]
        ) != "preserve_committed":
            return denied("recovery_commit_invalid")

        workspace = controller.workspace.path(
            task["project_id"]
        )

        before = inventory(workspace)

        if (
            digest_inventory(before)
            != record["after_digest"]
        ):
            return denied("recovery_checkpoint_invalid")

        if not controller._acceptance_scope_valid(
            policy, before
        ):
            return denied("recovery_scope_invalid")

        protected = store.read(
            "SELECT path,digest FROM protected_tests "
            "WHERE project_id=?",
            (task["project_id"],),
        )

        if any(
            before.get(row["path"]) != row["digest"]
            for row in protected
        ):
            return denied("existing_tests_changed")

        sessions = store.read(
            "SELECT ended,reason,digest FROM sessions "
            "WHERE id=? AND task_id=?",
            (record["session_id"], task_id),
        )

        if (
            len(sessions) != 1
            or sessions[0]["ended"] is None
            or sessions[0]["reason"]
            != "direct_patch_verified"
            or sessions[0]["digest"]
            != record["after_digest"]
        ):
            return denied("recovery_session_invalid")

        if not may_continue():
            return denied("operator_stop")

        verifier = IndependentPatchVerifier(
            expected_tests=expected,
            may_continue=may_continue,
        )

        ok, evidence = verifier(workspace)

        if inventory(workspace) != before:
            return denied("recovery_workspace_mutated")

        if not may_continue():
            return denied("operator_stop")

        required = "unittest_passed=" + str(expected)

        if ok is not True or evidence != required:
            return denied("recovery_verification_failed")

        if commits.recovery_action(
            record["session_id"]
        ) != "preserve_committed":
            return denied("recovery_commit_invalid")

        return {
            "status": "verified",
            "reason": "direct_patch_recovered",
            "session_id": record["session_id"],
            "checkpoint": record["after_digest"],
            "evidence": required,
            "tests": {
                name: digest
                for name, digest in before.items()
                if name.startswith("tests/")
                and name.endswith(".py")
            },
            "fallback_allowed": False,
            "task_completed": False,
        }

    except (ValueError, OSError, RuntimeError):
        return denied("recovery_integrity_failed")


def recover_committed_tasks(controller):
    """Finish interrupted committed repairs under worker_lock.

    Promotion recovery must already have succeeded.
    No model calls or new task attempts are permitted.
    """

    if os.geteuid() == 0:
        raise RuntimeError("recovery_root_denied")

    store = controller.store
    completed = 0

    tables = store.read(
        "SELECT name FROM sqlite_master "
        "WHERE type='table' AND name='patch_commits'"
    )

    if not tables:
        return 0

    tasks = store.read(
        "SELECT DISTINCT t.* FROM tasks t "
        "JOIN patch_commits p ON p.task_id=t.id "
        "WHERE t.status='running' "
        "AND p.state='committed' "
        "AND p.project_id=t.project_id "
        "AND p.after_digest=t.last_hash "
        "ORDER BY t.id"
    )

    for task in tasks:
        task_id = task["id"]

        if controller.stopping:
            break

        if not store.may_continue(task_id):
            continue

        if store.setting(route_key(task_id)) != "direct_patch":
            continue

        # Do not finish a task with an unresolved session.
        if store.read(
            "SELECT id FROM sessions "
            "WHERE task_id=? AND ended IS NULL",
            (task_id,),
        ):
            continue

        # Reserved requests must be reconciled by Store.recover.
        if store.read(
            "SELECT id FROM api_requests "
            "WHERE task_id=? AND status='reserved'",
            (task_id,),
        ):
            continue

        try:
            policy = controller._test_acceptance_policy(task)

            result = verify_committed_recovery(
                controller, task, policy
            )

        except (ValueError, OSError, RuntimeError):
            continue

        if result["status"] != "verified":
            continue

        if result.get("fallback_allowed") is not False:
            raise RuntimeError("recovery_fallback_invalid")

        if controller.stopping:
            break

        if not store.may_continue(task_id):
            continue

        fresh = store.task(task_id)

        if fresh["last_hash"] != result["checkpoint"]:
            continue

        # Re-read trusted policy before final completion.
        try:
            latest_policy = controller._test_acceptance_policy(
                fresh
            )
        except (ValueError, OSError, RuntimeError):
            continue

        if latest_policy != policy:
            continue

        workspace = controller.workspace.path(
            fresh["project_id"]
        )

        if (
            digest_inventory(inventory(workspace))
            != result["checkpoint"]
        ):
            continue

        status = store.finish(
            task_id,
            "succeeded",
            "recovered direct patch; " + result["evidence"],
            tests=result["tests"],
        )

        if status == "succeeded":
            completed += 1

    return completed
