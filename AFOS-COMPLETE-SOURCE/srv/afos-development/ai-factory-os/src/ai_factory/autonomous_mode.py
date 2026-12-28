"""Durable policy helpers for the opt-in autonomous operating mode.

The mode removes approval friction for ordinary development work while
preserving provider budgets, Telegram authentication, emergency stop, and
security gates.  This module contains no network or privileged operation.
"""

from __future__ import annotations

from dataclasses import dataclass

from .recovery_classification import (
    AMBIGUOUS,
    TEMPORARY,
    classify_recovery_reason,
)


AUTONOMOUS_SETTING = "runtime:autonomous_mode"
OPERATOR_ACTIVATION_SETTING = "runtime:autonomous_operator_activation"
RETRY_WAIT_SETTING = "runtime:temporary_retry_wait_seconds"
UNBOUNDED_RETRY_SETTING = "runtime:temporary_retry_unbounded"
VERIFICATION_SETTING = "runtime:independent_verification_required"


@dataclass(frozen=True)
class AutonomousPolicy:
    """Validated operational choices copied from configuration."""

    enabled: bool = False
    retry_wait_seconds: int = 120
    independent_verification_required: bool = True
    unlimited_sessions: bool = False
    unlimited_controller_restarts: bool = False

    def __post_init__(self):
        if type(self.enabled) is not bool:
            raise ValueError("invalid_autonomous_mode")
        if type(self.retry_wait_seconds) is not int or self.retry_wait_seconds < 1:
            raise ValueError("invalid_retry_wait_seconds")
        if type(self.independent_verification_required) is not bool:
            raise ValueError("invalid_verification_policy")
        if type(self.unlimited_sessions) is not bool:
            raise ValueError("invalid_session_policy")
        if type(self.unlimited_controller_restarts) is not bool:
            raise ValueError("invalid_restart_policy")


def policy_from_config(cfg) -> AutonomousPolicy:
    """Build policy without trusting model or remote values."""
    return AutonomousPolicy(
        enabled=bool(getattr(cfg, "autonomous_mode", False)),
        retry_wait_seconds=getattr(cfg, "temporary_retry_wait_seconds", 120),
        independent_verification_required=bool(
            getattr(cfg, "independent_verification_required", True)
        ),
        # Once explicitly enabled, ordinary temporary recovery has no
        # controller/session count cap. Request and task budgets remain in
        # force at their existing durable boundaries.
        unlimited_sessions=bool(
            getattr(cfg, "autonomous_mode", False)
            or getattr(cfg, "autonomous_unlimited_sessions", False)
        ),
        unlimited_controller_restarts=bool(
            getattr(cfg, "autonomous_mode", False)
            or getattr(cfg, "autonomous_unlimited_controller_restarts", False)
        ),
    )


def configure_store(store, cfg) -> AutonomousPolicy:
    """Persist the selected runtime policy for crash/restart continuity."""
    configured = policy_from_config(cfg)
    with store.tx() as conn:
        activated = store.value(conn, OPERATOR_ACTIVATION_SETTING, "0") == "1"
        enabled = configured.enabled or activated
        policy = AutonomousPolicy(
            enabled=enabled,
            retry_wait_seconds=configured.retry_wait_seconds,
            independent_verification_required=configured.independent_verification_required,
            unlimited_sessions=enabled or configured.unlimited_sessions,
            unlimited_controller_restarts=enabled or configured.unlimited_controller_restarts,
        )
        store.put(conn, AUTONOMOUS_SETTING, int(policy.enabled))
        store.put(conn, RETRY_WAIT_SETTING, policy.retry_wait_seconds)
        store.put(conn, UNBOUNDED_RETRY_SETTING, int(
            policy.enabled
        ))
        store.put(conn, VERIFICATION_SETTING, int(policy.independent_verification_required))
        store.event(
            conn, None, "runtime_policy_loaded",
            "autonomous_mode=" + ("1" if policy.enabled else "0"),
        )
    return policy


def set_operator_activation(store, enabled: bool) -> bool:
    """Persist an explicit local activation without touching task history."""
    if type(enabled) is not bool:
        raise ValueError("invalid_autonomous_activation")
    with store.tx() as conn:
        store.put(conn, OPERATOR_ACTIVATION_SETTING, int(enabled))
        store.put(conn, AUTONOMOUS_SETTING, int(enabled))
        store.event(
            conn, None, "autonomous_mode_" + ("enabled" if enabled else "disabled"),
            "operator_activation",
        )
    return enabled


def is_autonomous(store, conn=None) -> bool:
    if conn is None:
        with store.tx() as owned:
            return is_autonomous(store, owned)
    return store.value(conn, AUTONOMOUS_SETTING, "0") == "1"


def classify_retry(reason: str) -> str:
    """Return the recovery class used at the retry boundary."""
    return classify_recovery_reason(reason)


def retry_decision(reason: str, *, autonomous: bool) -> str:
    """Return retry, ambiguous, or terminal for one completed operation."""
    failure_class = classify_retry(reason)
    if failure_class == AMBIGUOUS:
        return "ambiguous"
    if failure_class == TEMPORARY:
        return "retry" if autonomous else "bounded_retry"
    return "terminal"


def retry_delay(reason: str, *, autonomous: bool, default: int = 30) -> int:
    if autonomous and classify_retry(reason) == TEMPORARY:
        return 120
    return default


def normal_development_approval_required(store, conn=None) -> bool:
    return not is_autonomous(store, conn)

