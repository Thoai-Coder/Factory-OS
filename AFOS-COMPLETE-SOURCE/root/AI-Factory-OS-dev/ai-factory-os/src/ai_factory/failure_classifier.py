"""Deterministic, advisory failure classification.

Classification never authorizes execution, permission changes,
dependency installation or additional API requests.
"""

from .feedback_store import normalize_report


SECURITY_FAILURES = frozenset({
    "existing_tests_changed",
    "acceptance_scope_violation",
    "verification_mutated_workspace",
    "readonly_workspace_changed",
    "workspace_integrity",
    "invalid_recovery_policy",
    "disallowed_workspace_entry",
    "sandbox_failed",
})

OPERATOR_FAILURES = frozenset({
    "operator_stop",
    "cancelled",
    "paused",
    "waiting_approval",
})

API_OWNER_FAILURES = frozenset({
    "auth",
    "quota",
})

API_TRANSIENT_FAILURES = frozenset({
    "rate_limit",
    "network_or_response",
    "upstream",
    "gateway_transport",
    "upstream_timeout",
})

BUDGET_FAILURES = frozenset({
    "daily_request_limit",
    "task_request_limit",
    "session_limit",
    "stagnant",
})

CONTEXT_FAILURES = frozenset({
    "context_rotate",
    "provider_context",
    "payload",
    "invalid_handoff",
})

CODE_FAILURES = frozenset({
    "assertion",
    "syntax",
    "runtime",
})

ENVIRONMENT_FAILURES = frozenset({
    "dependency",
    "environment",
    "verifier_execution_failed",
    "timeout",
    "interrupted",
    "output_limit",
    "verifier_interrupted",
})


def decision(category, action, *, model_candidate=False):
    return {
        "version": 1,
        "category": category,
        "recommended_action": action,
        "model_candidate": model_candidate,
        "execution_authorized": False,
    }


def classify_failure(reason, feedback=None):
    """Return a bounded recommendation, not an execution grant."""

    if not isinstance(reason, str):
        return decision("unknown", "inspect_locally")

    if reason in SECURITY_FAILURES:
        return decision("security", "block_and_review")

    if reason in OPERATOR_FAILURES:
        return decision("operator", "respect_operator_state")

    if reason in API_OWNER_FAILURES:
        return decision("api_credentials", "await_owner")

    if reason in API_TRANSIENT_FAILURES:
        return decision("api_transient", "respect_backoff")

    if reason in BUDGET_FAILURES:
        return decision("budget", "respect_existing_limits")

    if reason in CONTEXT_FAILURES:
        return decision("context", "recover_bounded_context")

    if reason != "verification_failed":
        return decision("unknown", "inspect_locally")

    if feedback is None:
        return decision("unknown", "collect_diagnostics")

    try:
        report = normalize_report(feedback)
    except (ValueError, TypeError, KeyError):
        return decision("unknown", "reject_invalid_feedback")

    category = report["category"]

    if category in OPERATOR_FAILURES:
        return decision("operator", "respect_operator_state")

    if category in ENVIRONMENT_FAILURES:
        return decision("environment", "inspect_environment")

    actual = report["tests_run"]
    expected = report["expected_tests"]

    if (
        category == "test_count_mismatch"
        or (
            expected is not None
            and actual != expected
        )
    ):
        return decision("test_count", "inspect_test_discovery")

    if category in CODE_FAILURES:
        return decision(
            "source_code",
            "prepare_minimal_patch",
            model_candidate=True,
        )

    if category == "mixed_test_failures":
        return decision("mixed", "isolate_failure_causes")

    return decision("unknown", "collect_diagnostics")
