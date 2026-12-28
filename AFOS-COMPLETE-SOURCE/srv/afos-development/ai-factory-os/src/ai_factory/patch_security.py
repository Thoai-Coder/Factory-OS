"""Conservative secret screening and provider failure policy."""

import re

from .provider import ProviderError


MAX_EXPORT_BYTES = 24000

PATTERNS = (
    re.compile(
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----",
        re.I,
    ),
    re.compile(
        r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"
    ),
    re.compile(
        r"\b(?:sk-[A-Za-z0-9_-]{16,}|"
        r"gh[pousr]_[A-Za-z0-9]{20,}|"
        r"github_pat_[A-Za-z0-9_]{20,}|"
        r"AIza[A-Za-z0-9_-]{30,})\b"
    ),
    re.compile(
        r"\b[0-9]{6,12}:[A-Za-z0-9_-]{30,}\b"
    ),
    re.compile(
        r"\bBearer\s+[A-Za-z0-9._~+/-]{12,}",
        re.I,
    ),
    re.compile(
        r"""(?ix)
        \b(?:api[_-]?key|access[_-]?token|
        refresh[_-]?token|bot[_-]?token|
        password|passwd|client[_-]?secret|
        private[_-]?key|secret[_-]?key)
        ["']?\s*[:=]\s*
        ["'][^"'\r\n]{1,}["']
        """
    ),
    re.compile(
        r"\b[a-z][a-z0-9+.-]*://"
        r"[^/\s:@]+:[^/\s@]+@",
        re.I,
    ),
)

OWNER_ERRORS = frozenset({
    "auth",
    "quota",
})

TRANSIENT_ERRORS = frozenset({
    "rate_limit",
    "network_or_response",
    "upstream",
    "gateway_transport",
    "upstream_timeout",
})

BUDGET_ERRORS = frozenset({
    "api_paused",
    "daily_request_limit",
    "task_request_limit",
    "patch_request_limit",
    "session_request_limit",
    "session_context_limit",
    "session_closed",
    "task_not_running",
    "patch_task_required",
    "patch_session_required",
})

LOCAL_ERRORS = frozenset({
    "source_export_denied",
    "secret_export_denied",
    "export_size_limit",
    "invalid_patch_response",
    "invalid_patch_proposal",
    "context_rotate",
    "provider_context",
    "payload",
    "provider_request",
    "invalid_json",
    "operator_stop",
    "cancelled",
})

KNOWN_ERRORS = (
    OWNER_ERRORS
    | TRANSIENT_ERRORS
    | BUDGET_ERRORS
    | LOCAL_ERRORS
)


def assert_safe_export(text, *, known_secrets=()):
    if not isinstance(text, str):
        raise ProviderError("source_export_denied")

    if len(text.encode("utf-8")) > MAX_EXPORT_BYTES:
        raise ProviderError("export_size_limit")

    # Match known credentials without including them
    # in exceptions, diagnostics or request bodies.
    for secret in known_secrets:
        if isinstance(secret, str) and secret:
            if secret in text:
                raise ProviderError(
                    "secret_export_denied"
                )

    for pattern in PATTERNS:
        if pattern.search(text):
            raise ProviderError("secret_export_denied")


def safe_category(error):
    category = getattr(error, "category", None)

    if category is None and isinstance(error, ValueError):
        category = str(error)

    if isinstance(category, str) and category in KNOWN_ERRORS:
        return category

    return "unknown_provider_error"


def apply_provider_failure(store, cfg, category):
    if category not in KNOWN_ERRORS:
        return "blocked"

    with store.tx() as conn:
        now = store.clock()

        if category in OWNER_ERRORS:
            store.put(conn, "api_reason", category)
            store.put(
                conn, "api_until", now + 31536000
            )
            store.event(
                conn, None,
                "api_blocked", category, True
            )
            return "await_owner"

        if category in TRANSIENT_ERRORS:
            # Do not overwrite an existing owner block.
            if store.value(
                conn, "api_reason"
            ) in OWNER_ERRORS:
                return "await_owner"

            if (
                store.value(
                    conn, "api_reason"
                ) == "daily_request_limit"
                and store.api_blocked(conn, now)
            ):
                return "backoff"

            failures = int(store.value(
                conn, "api_failures", "0"
            )) + 1

            previous = float(store.value(
                conn, "api_until", "0"
            ))

            from .recovery_classification import (
                TEMPORARY, classify_recovery_reason,
            )
            delay = (
                getattr(cfg, "temporary_retry_wait_seconds", 120)
                if getattr(cfg, "autonomous_mode", False)
                and classify_recovery_reason(category) == TEMPORARY
                else min(3600, 30 * 2 ** min(failures, 7))
            )

            store.put(
                conn, "api_reason", category
            )
            store.put(
                conn, "api_failures", failures
            )

            store.put(
                conn, "api_until",
                max(previous, now + delay)
            )

            if failures == cfg.max_provider_failures:
                store.event(
                    conn, None,
                    "api_backoff", category, True
                )

            return "backoff"

        if category == "daily_request_limit":
            if store.value(
                conn, "api_reason"
            ) in OWNER_ERRORS:
                return "await_owner"

            store.put(
                conn, "api_reason",
                "daily_request_limit"
            )

            store.event(
                conn, None,
                "api_backoff",
                "daily_request_limit", True
            )

            previous = float(store.value(
                conn, "api_until", "0"
            ))

            store.put(
                conn, "api_until",
                max(
                    previous,
                    now - now % 86400 + 86400
                )
            )

            return "backoff"

        if category in BUDGET_ERRORS:
            return "budget_denied"

    return "blocked"
