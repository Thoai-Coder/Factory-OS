"""Recover committed batch tasks without contacting a provider."""

import os

from .batch_bridge import BatchBridge
from .batch_catalog import BatchCatalog
from .patch_route import route_key
from .patch_verifier import IndependentPatchVerifier
from .patch_promotion import digest_inventory
from .workspace import inventory


def recover_committed_batch_tasks(controller):
    if os.geteuid() == 0:
        raise RuntimeError("recovery_root_denied")

    store = controller.store

    tables = {
        row["name"]
        for row in store.read(
            "SELECT name FROM sqlite_master "
            "WHERE type='table'"
        )
    }

    if not {"batch_commits", "batch_catalog"} <= tables:
        return 0

    rows = store.read(
        "SELECT t.*, b.session_id AS recovery_session "
        "FROM tasks t "
        "JOIN batch_commits b ON b.task_id=t.id "
        "JOIN batch_catalog a ON a.session_id=b.session_id "
        "WHERE t.status='running' "
        "AND b.state='committed' "
        "AND a.state='resolved' "
        "AND b.project_id=t.project_id "
        "AND b.after_digest=t.last_hash "
        "ORDER BY t.id"
    )

    completed = 0
    catalog = BatchCatalog(
        BatchBridge(store, controller.workspace)
    )

    for task in rows:
        task_id = task["id"]
        session = task["recovery_session"]
        digest = task["last_hash"]

        def may_continue():
            return (
                not controller.stopping
                and store.may_continue(task_id)
            )

        if not may_continue():
            continue

        if store.setting(route_key(task_id)) != "batch_patch":
            continue

        if sum(r["id"] == task_id for r in rows) != 1:
            continue

        if store.read(
            "SELECT id FROM sessions "
            "WHERE task_id=? AND ended IS NULL",
            (task_id,),
        ):
            continue

        if store.read(
            "SELECT id FROM api_requests "
            "WHERE task_id=? AND status='reserved'",
            (task_id,),
        ):
            continue

        try:
            policy = controller._test_acceptance_policy(task)

            if not policy:
                continue

            expected = policy["expected_tests"]
            required = "unittest_passed=" + str(expected)

            record, scope, state = catalog.load(session)

            if (
                state != "resolved"
                or record["task_id"] != task_id
                or record["project_id"] != task["project_id"]
                or record["after"] != digest
                or record["expected_tests"] != expected
            ):
                continue

            before, after = (
                catalog.bridge.commits.validate_scope(
                    record, scope
                )
            )

            evidence = store.read(
                "SELECT 1 FROM batch_commits b "
                "JOIN checkpoints c "
                "ON c.session_id=b.session_id "
                "AND c.task_id=b.task_id "
                "JOIN sessions s ON s.id=b.session_id "
                "WHERE b.task_id=? AND b.session_id=? "
                "AND b.state='committed' "
                "AND b.after_digest=? "
                "AND c.digest=? AND c.evidence=? "
                "AND s.task_id=b.task_id "
                "AND s.ended IS NOT NULL "
                "AND s.reason='batch_patch_verified' "
                "AND s.digest=?",
                (
                    task_id, session, digest,
                    digest, required, digest,
                ),
            )

            if len(evidence) != 1:
                continue

            workspace = controller.workspace.path(
                task["project_id"]
            )

            current = inventory(workspace)

            if (
                current != after
                or digest_inventory(current) != digest
                or not controller._acceptance_scope_valid(
                    policy, current
                )
            ):
                continue

            protected = store.read(
                "SELECT path,digest FROM protected_tests "
                "WHERE project_id=?",
                (task["project_id"],),
            )

            if any(
                current.get(row["path"]) != row["digest"]
                for row in protected
            ):
                continue

            verifier = IndependentPatchVerifier(
                expected_tests=expected,
                may_continue=may_continue,
            )

            result = verifier(workspace)

            if result != (True, required):
                continue

            if not may_continue():
                continue

            fresh = store.task(task_id)

            if (
                fresh["last_hash"] != digest
                or controller._test_acceptance_policy(fresh)
                    != policy
                or inventory(workspace) != current
            ):
                continue

            tests = {
                path: value
                for path, value in current.items()
                if path.startswith("tests/")
                and path.endswith(".py")
            }

            status = store.finish(
                task_id,
                "succeeded",
                required,
                "recovered batch patch; " + required,
                tests=tests,
            )

            if status == "succeeded":
                completed += 1

        except (ValueError, OSError, RuntimeError):
            continue

    return completed
