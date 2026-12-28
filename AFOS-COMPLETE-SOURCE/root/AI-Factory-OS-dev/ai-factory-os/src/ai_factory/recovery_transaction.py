"""Fail-closed recovery transaction.

Not connected to a live provider or Controller.
"""

import json
import math

from .api_recovery_schedule import RecoverySchedule
from .api_recovery_policy import (
    RecoveryState,
    recovery_decision,
)
from .recovery_reservation import (
    GENERATION,
    BINDING,
)

MAX_EVIDENCE_AGE = 120


class RecoveryTransaction:
    def __init__(
        self, store, *, enforce_persisted_safety=False
    ):
        if type(enforce_persisted_safety) is not bool:
            raise ValueError("invalid_safety_policy")

        self.store = store
        self.schedule = RecoverySchedule(store)
        self.enforce_persisted_safety = enforce_persisted_safety

    def apply(
        self,
        binding,
        *,
        verified_at=None,
        credential_valid=False,
        model_ready=False,
        enabled=False,
        emergency_stop=True,
        security_blocked=True,
        approval_pending=True,
        daily_limit=0,
        task_limit=None,
    ):
        if not isinstance(binding, dict):
            return False, "invalid_binding"

        if type(daily_limit) is not int or daily_limit <= 0:
            return False, "invalid_budget"

        if (
            type(verified_at) not in (int, float)
            or not math.isfinite(verified_at)
        ):
            return False, "invalid_evidence"

        with self.store.tx() as c:
            now = self.store.clock()

            if self.enforce_persisted_safety:
                from .recovery_safety import recovery_locks

                locks = recovery_locks(self.store, c)

                if self.store.value(c, "paused", "0") != "0":
                    return False, "operator_paused"

                if locks["emergency_stop"]:
                    return False, "emergency_stop"

                if locks["security_blocked"]:
                    return False, "security_blocked"

                if locks["approval_pending"]:
                    return False, "approval_pending"


            raw = self.store.value(c, BINDING)

            try:
                saved = json.loads(raw)
            except (ValueError, TypeError):
                return False, "invalid_binding"

            if saved != binding:
                return False, "binding_changed"

            required = {
                "request_id",
                "lease",
                "schedule_generation",
                "block_generation",
                "reason",
                "created",
            }

            if not required.issubset(binding):
                return False, "invalid_binding"

            if not self.store.api_blocked(c, now):
                return False, "gate_open"

            state = self.schedule.load(c)

            if not state:
                return False, "schedule_missing"

            if (
                state["lease"] != binding["lease"]
                or state["generation"]
                != binding["schedule_generation"]
                or now >= state["lease_until"]
            ):
                return False, "lease_invalid"

            reason = self.store.value(c, "api_reason")

            generation = self.store.value(
                c, GENERATION
            )

            if (
                not generation
                or generation != binding["block_generation"]
                or reason != binding["reason"]
            ):
                return False, "block_changed"

            row = c.execute(
                """
                SELECT * FROM api_requests
                WHERE id=? AND purpose='recovery_probe'
                """,
                (binding["request_id"],),
            ).fetchone()

            if (
                row is None
                or row["status"] != "ok"
                or row["task_id"] is not None
                or row["session_id"] is not None
                or row["started"] != binding["created"]
            ):
                return False, "probe_not_verified"

            if c.execute(
                "SELECT 1 FROM tasks WHERE status='running'"
            ).fetchone():
                return False, "task_running"

            used = c.execute(
                "SELECT count(*) FROM api_requests "
                "WHERE started>=?",
                (now-now%86400,),
            ).fetchone()[0]

            allowed, why = recovery_decision(
                RecoveryState(
                    reason=reason,
                    operator_paused=(
                        self.store.value(
                            c, "paused", "0"
                        ) != "0"
                    ),
                    emergency_stop=emergency_stop,
                    security_blocked=security_blocked,
                    approval_pending=approval_pending,
                    budget_available=used < daily_limit,
                    credential_valid=credential_valid,
                    model_ready=model_ready,
                    evidence_fresh=(
                        row["started"] <= verified_at <= now
                        and now-verified_at <= MAX_EVIDENCE_AGE
                    ),
                    same_block_generation=True,
                    automatic_recovery_enabled=enabled,
                )
            )

            if not allowed:
                return False, why

            # Do not modify tasks, attempts, checkpoints,
            # sessions or existing API ledger entries.
            self.store.put(c, "api_reason", "")
            self.store.put(c, "api_until", 0)
            self.store.put(c, "api_failures", 0)

            from .recovery_tasks import resume_eligible_tasks

            if self.enforce_persisted_safety:
                # Missing task budget must not authorize
                # automatic task admission.
                resume_eligible_tasks(
                    self.store, c, now,
                    task_limit=(
                        task_limit
                        if task_limit is not None else 0
                    ),
                    daily_limit=daily_limit,
                    incident_generation=generation,
                    require_incident=True,
                )
            else:
                resume_eligible_tasks(
                    self.store, c, now
                )

            self.store.event(
                c,
                None,
                "api_recovered",
                "API da duoc xac minh va mo khoa.",
                True,
            )

            return True, "recovered"
