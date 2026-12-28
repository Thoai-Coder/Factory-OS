"""Budget admission policy for recovery probes."""

from dataclasses import dataclass
from datetime import datetime, timezone
from .api_recovery_policy import budget_threshold

MAX_PAID_PROBES_PER_DAY = 3


@dataclass(frozen=True)
class ProbeBudget:
    authorized: bool = False
    daily_limit: int = 0
    daily_used: int = 0
    probe_limit: int = 0
    probes_used: int = 0
    operator_paused: bool = True
    emergency_stop: bool = True
    security_blocked: bool = True


def admit_paid_probe(state):
    if not isinstance(state, ProbeBudget):
        return False, "invalid_budget"

    for name in (
        "authorized",
        "operator_paused",
        "emergency_stop",
        "security_blocked",
    ):
        if type(getattr(state, name)) is not bool:
            return False, "invalid_budget"

    for name in (
        "daily_limit",
        "daily_used",
        "probe_limit",
        "probes_used",
    ):
        value = getattr(state, name)
        if type(value) is not int or value < 0:
            return False, "invalid_budget"

    if not state.authorized:
        return False, "not_authorized"

    if state.operator_paused or state.emergency_stop:
        return False, "operator_stop"

    if state.security_blocked:
        return False, "security_block"

    if state.daily_used >= state.daily_limit:
        return False, "daily_request_limit"

    if state.probe_limit > MAX_PAID_PROBES_PER_DAY:
        return False, "probe_limit_invalid"

    if state.probes_used >= state.probe_limit:
        return False, "probe_budget_exhausted"

    return True, "eligible"


def utc_day_start(now):
    return datetime.fromtimestamp(
        now, timezone.utc
    ).replace(
        hour=0, minute=0,
        second=0, microsecond=0,
    ).timestamp()


def usage_snapshot(conn, now, daily_limit):
    if type(daily_limit) is not int or daily_limit <= 0:
        raise ValueError("invalid_daily_limit")

    start = utc_day_start(now)

    row = conn.execute(
        """
        SELECT
            count(*) AS requests,
            coalesce(sum(
                CASE WHEN purpose='recovery_probe'
                THEN 1 ELSE 0 END
            ),0) AS probes,
            coalesce(sum(input_tokens),0) AS input_tokens,
            coalesce(sum(output_tokens),0) AS output_tokens,
            coalesce(sum(
                CASE WHEN input_tokens IS NULL
                OR output_tokens IS NULL
                THEN 1 ELSE 0 END
            ),0) AS unknown_usage
        FROM api_requests
        WHERE started >= ? AND started < ?
        """,
        (start, start + 86400),
    ).fetchone()

    requests = int(row["requests"])

    return {
        "day_start": start,
        "requests": requests,
        "request_limit": daily_limit,
        "remaining": max(0, daily_limit-requests),
        "probes": int(row["probes"]),
        "known_input_tokens": int(row["input_tokens"]),
        "known_output_tokens": int(row["output_tokens"]),
        "unknown_usage_requests": int(row["unknown_usage"]),
        "threshold": budget_threshold(
            requests, daily_limit
        ),
    }
