"""Pure recovery-state classification for bounded batch repairs."""

from .patch_scope import (
    validate_inventory,
    validate_repair_inventory,
    build_repair_scope,
)


def classify_batch_state(
    before,
    after,
    current,
    *,
    scope,
):
    for content in (before, after, current):
        validate_inventory(content)

    trusted = build_repair_scope(
        trusted_baseline=scope["trusted_baseline"],
        current_inventory=scope["current_inventory"],
        protected_tests=scope["protected_tests"],
        allowed_paths=scope["editable_paths"],
        authorized_new_tests=scope["editable_new_tests"],
    )

    if before != trusted["current_inventory"]:
        raise ValueError("recovery_baseline_mismatch")

    changed = validate_repair_inventory(
        trusted, after
    )

    if set(current) != set(before):
        raise ValueError("recovery_file_set_changed")

    applied = set()
    pending = set()

    for path in before:
        actual = current[path]

        if path not in changed:
            if actual != before[path]:
                raise ValueError(
                    "recovery_external_mutation"
                )
            continue

        if actual == before[path]:
            pending.add(path)

        elif actual == after[path]:
            applied.add(path)

        else:
            raise ValueError(
                "recovery_unknown_file_version"
            )

    if not applied:
        state = "original"

    elif not pending:
        state = "applied"

    else:
        state = "partial"

    return {
        "state": state,
        "changed_paths": sorted(changed),
        "applied_paths": sorted(applied),
        "pending_paths": sorted(pending),
    }


def recovery_plan(
    before,
    after,
    current,
    *,
    scope,
    sqlite_state,
):
    if sqlite_state not in (
        "prepared",
        "committed",
        "rolled_back",
    ):
        raise ValueError("invalid_transaction_state")

    result = classify_batch_state(
        before,
        after,
        current,
        scope=scope,
    )

    state = result["state"]

    if sqlite_state == "committed":
        if state != "applied":
            raise ValueError(
                "committed_workspace_inconsistent"
            )

        action = "preserve_committed"
        restore = []

    elif sqlite_state == "rolled_back":
        if state != "original":
            raise ValueError(
                "rollback_workspace_inconsistent"
            )

        action = "preserve_original"
        restore = []

    elif state == "original":
        action = "preserve_original"
        restore = []

    else:
        action = "rollback_required"
        restore = result["applied_paths"]

    return {
        **result,
        "action": action,
        "restore_paths": restore,
        "execution_authorized": False,
    }
