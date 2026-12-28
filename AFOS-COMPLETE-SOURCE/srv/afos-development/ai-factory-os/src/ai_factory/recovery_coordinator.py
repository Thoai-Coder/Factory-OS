"""Offline-testable recovery orchestration.

Transport and policy must be supplied by trusted
controller code, never by model output or Telegram input.
"""

import json
from dataclasses import dataclass

from .api_recovery_schedule import RecoverySchedule
from .recovery_reservation import RecoveryReservation
from .recovery_transaction import RecoveryTransaction
from .recovery_probe import (
    ProbeChallenge,
    verify_response,
)
from .provider import error_category


@dataclass(frozen=True)
class RecoveryPolicy:
    enabled: bool = False
    paid_probe_authorized: bool = False
    daily_limit: int = 0
    probe_limit: int = 0
    task_limit: int = 0
    emergency_stop: bool = True
    security_blocked: bool = True
    approval_pending: bool = True


class RecoveryCoordinator:
    def __init__(
        self, store, model, transport, policy,
        *, enforce_persisted_safety=False
    ):
        self.store = store
        self.model = model
        self.transport = transport
        self.policy = policy
        self.schedule = RecoverySchedule(store)
        self.reservation = RecoveryReservation(store)
        self.transaction = RecoveryTransaction(
            store,
            enforce_persisted_safety=enforce_persisted_safety,
        )

    def eligible_policy(self):
        policy = self.policy()

        if not isinstance(policy, RecoveryPolicy):
            return None

        for name in (
            "enabled",
            "paid_probe_authorized",
            "emergency_stop",
            "security_blocked",
            "approval_pending",
        ):
            if type(getattr(policy, name)) is not bool:
                return None

        if (
            not policy.enabled
            or not policy.paid_probe_authorized
            or policy.emergency_stop
            or policy.security_blocked
            or policy.approval_pending
        ):
            return None

        if (
            type(policy.daily_limit) is not int
            or policy.daily_limit <= 0
            or type(policy.probe_limit) is not int
            or not 1 <= policy.probe_limit <= 3
        ):
            return None

        return policy

    def tick(self, manual=False):
        if type(manual) is not bool:
            return "invalid_request"

        policy = self.eligible_policy()

        if policy is None:
            return "policy_denied"

        challenge = ProbeChallenge.create(self.model)

        wire = json.dumps(
            challenge.body(),
            separators=(",", ":"),
        ).encode()

        ticket = self.schedule.claim(
            enabled=True,
            manual=manual,
        )

        if not ticket:
            return "not_due"

        try:
            binding = self.reservation.reserve(
                ticket,
                daily_limit=policy.daily_limit,
                probe_limit=policy.probe_limit,
                authorized=policy.paid_probe_authorized,
                emergency_stop=policy.emergency_stop,
                security_blocked=policy.security_blocked,
                request_bytes=len(wire),
                manual=manual,
                enforce_persisted_safety=(
                    self.transaction.enforce_persisted_safety
                ),
            )
        except ValueError:
            self.schedule.complete(
                ticket, "budget_denied"
            )
            return "reservation_denied"

        # Recheck policy and incident before transport.
        if self.eligible_policy() != policy:
            self.reservation.complete(
                binding, "cancelled"
            )
            self.schedule.complete(
                ticket, "interrupted"
            )
            return "policy_changed"

        with self.store.tx() as c:
            now = self.store.clock()

            allowed = (
                self.store.value(
                    c, "paused", "0"
                ) == "0"
                and self.store.api_blocked(c, now)
                and self.store.value(
                    c, "api_recovery:generation"
                ) == binding["block_generation"]
            )

            if self.transaction.enforce_persisted_safety:
                from .recovery_safety import recovery_locks
                allowed = allowed and not any(
                    recovery_locks(self.store, c).values()
                )

            state = self.schedule.load(c)

            allowed = (
                allowed
                and state is not None
                and state["lease"] == binding["lease"]
                and now < state["lease_until"]
            )

        if not allowed:
            self.reservation.complete(
                binding, "cancelled"
            )
            self.schedule.complete(
                ticket, "interrupted"
            )
            return "state_changed"

        try:
            status, raw = self.transport(wire)

            verified, _ = verify_response(
                challenge, status, raw
            )

            if not verified:
                category = (
                    error_category(status, raw)
                    if type(status) is int
                    and isinstance(raw, bytes)
                    else "model_unverified"
                )

                ledger_status = (
                    category
                    if category in (
                        "auth", "quota",
                        "rate_limit", "upstream",
                    )
                    else "model_unverified"
                )

                outcome = {
                    "auth": "credential_invalid",
                    "quota": "quota",
                    "rate_limit": "rate_limit",
                    "upstream": "unavailable",
                }.get(
                    ledger_status, "model_unverified"
                )

                self.reservation.complete(
                    binding, ledger_status
                )

                self.schedule.complete(
                    ticket, outcome
                )

                return ledger_status

            verified_at = self.store.clock()

            data = json.loads(raw)
            usage = data.get("usage")

        except Exception:
            # Never export raw exception text.
            self.reservation.complete(
                binding, "ambiguous"
            )

            self.schedule.complete(
                ticket, "ambiguous"
            )

            return "ambiguous"

        if not self.reservation.complete(
            binding, "ok", usage
        ):
            return "completion_denied"

        current = self.eligible_policy()

        if current is None or current != policy:
            self.schedule.complete(
                ticket, "interrupted"
            )
            return "policy_changed"

        recovered, reason = self.transaction.apply(
            binding,
            verified_at=verified_at,
            credential_valid=True,
            model_ready=True,
            enabled=current.enabled,
            emergency_stop=current.emergency_stop,
            security_blocked=current.security_blocked,
            approval_pending=current.approval_pending,
            daily_limit=current.daily_limit,
            task_limit=current.task_limit,
        )

        if not recovered:
            self.schedule.complete(
                ticket, "interrupted"
            )
            return reason

        return "recovered"
