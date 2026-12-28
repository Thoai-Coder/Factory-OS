"""Conservative repair routing without API side effects."""

from .direct_patch import validate_source_path
from .failure_classifier import classify_failure


def select_route(
    *,
    direct_enabled,
    batch_enabled,
    policy,
    current,
    feedback,
    locations,
    stopping=False,
    budget_available=True,
    pinned=False,
):
    if stopping:
        return "blocked", "operator_stop"

    if pinned:
        return "blocked", "repair_recovery_required"

    if not direct_enabled and not batch_enabled:
        return "normal", "repair_route_disabled"

    if not budget_available:
        return "blocked", "repair_budget_exhausted"

    if not isinstance(policy, dict):
        return "blocked", "repair_policy_missing"

    decision = classify_failure(
        "verification_failed",
        feedback,
    )

    if decision.get("model_candidate") is not True:
        return "blocked", "repair_failure_not_eligible"

    if feedback.get("expected_tests") != policy.get(
        "expected_tests"
    ):
        return "blocked", "repair_test_count_mismatch"

    try:
        allowed = frozenset(policy["allowed_paths"])
        baseline = policy["baseline_inventory"]

        if not set(baseline) <= set(current):
            return "blocked", "repair_removed_files"

        if set(current) - set(baseline) != (
            allowed - set(baseline)
        ):
            return "blocked", "repair_scope_invalid"

        changed = {
            name for name in baseline
            if baseline[name] != current[name]
        }

        if not changed <= allowed:
            return "blocked", "repair_scope_invalid"

        if any(
            name.startswith("tests/")
            for name in changed
        ):
            return "blocked", "protected_tests_changed"

        paths = frozenset(
            name for name in allowed
            if name.startswith("src/")
        )

        for name in paths:
            validate_source_path(name)

        if not paths or not paths <= set(current):
            return "blocked", "repair_source_scope_invalid"

    except (KeyError, TypeError, ValueError):
        return "blocked", "repair_scope_invalid"

    if len(paths) == 1 and direct_enabled:
        return "direct", "single_source_scope"

    if batch_enabled:
        if not 1 <= len(paths) <= 4:
            return "blocked", "batch_file_limit"

        if set(current) != set(baseline):
            return "blocked", "batch_new_tests_denied"

        if (
            not isinstance(locations, dict)
            or not locations
            or not set(locations) <= paths
        ):
            return "blocked", "batch_locations_missing"

        for path, location in locations.items():
            if (
                not isinstance(location, dict)
                or not set(location) <= {
                    "lines", "symbols"
                }
            ):
                return "blocked", "batch_location_invalid"

            lines = location.get("lines", [])
            symbols = location.get("symbols", [])

            if (
                not isinstance(lines, (list, tuple))
                or not isinstance(symbols, (list, tuple))
                or not 1 <= len(lines) + len(symbols) <= 4
                or any(
                    type(line) is not int or line < 1
                    for line in lines
                )
                or any(
                    not isinstance(symbol, str)
                    or not symbol
                    or not all(
                        part.isidentifier()
                        for part in symbol.split(".")
                    )
                    for symbol in symbols
                )
            ):
                return "blocked", "batch_location_invalid"

        return "batch", "localized_source_scope"

    if direct_enabled:
        return "direct", "existing_direct_route"

    return "blocked", "repair_route_unavailable"


def task_permissions(store, task_id):
    if type(task_id) is not int or task_id <= 0:
        raise ValueError("invalid_task_id")

    return {
        "direct_enabled": (
            store.setting("direct_patch_enabled") == "1"
            and store.setting(
                "direct_patch_export:" + str(task_id)
            ) == "1"
        ),
        "batch_enabled": (
            store.setting("batch_patch_enabled") == "1"
            and store.setting(
                "batch_patch_export:" + str(task_id)
            ) == "1"
        ),
    }
