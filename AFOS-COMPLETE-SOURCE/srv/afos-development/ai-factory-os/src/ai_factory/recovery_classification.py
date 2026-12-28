"""Shared, fail-closed classification for recovery boundaries.

The class describes what is known about a failure. It does not authorize a
retry or a provider request. Durable budgets and operator gates remain the
authority for those decisions.
"""

from __future__ import annotations


TEMPORARY = "temporary"
PERMANENT = "permanent"
AMBIGUOUS = "ambiguous"
CONTEXT_OVERFLOW = "context_overflow"
UNKNOWN = "unknown"


_ALIASES = {
    "network": "network_or_response",
    "upstream_timeout": "upstream_timeout",
    "provider_context": "provider_context",
    "context_exhausted": "context_exhausted",
}

_TEMPORARY = frozenset({
    "rate_limit",
    "upstream",
    "timeout",
    "network",
    "model_unavailable",
})

_PERMANENT = frozenset({
    "auth",
    "quota",
    "balance",
    "budget",
    "daily_request_limit",
    "task_request_limit",
    "security",
    "approval",
    "repair_exhausted",
    "secret_export_denied",
    "source_export_denied",
    "invalid_endpoint",
    "model_denied",
    "remote_state_denied",
    "remote_tool_denied",
})

_AMBIGUOUS = frozenset({
    "ambiguous",
    "network_or_response",
    "gateway_transport",
    "upstream_timeout",
})

_CONTEXT = frozenset({
    "context_rotate",
    "provider_context",
    "context_exhausted",
    "payload",
})


def canonical_reason(reason):
    """Return a bounded reason string without interpreting remote text."""
    if not isinstance(reason, str) or len(reason) > 120:
        return ""
    return _ALIASES.get(reason, reason)


def classify_recovery_reason(reason):
    """Classify a local reason as temporary, permanent, ambiguous or context."""
    reason = canonical_reason(reason)
    if reason in _CONTEXT:
        return CONTEXT_OVERFLOW
    if reason in _AMBIGUOUS:
        return AMBIGUOUS
    if reason in _PERMANENT:
        return PERMANENT
    if reason in _TEMPORARY:
        return TEMPORARY
    return UNKNOWN

