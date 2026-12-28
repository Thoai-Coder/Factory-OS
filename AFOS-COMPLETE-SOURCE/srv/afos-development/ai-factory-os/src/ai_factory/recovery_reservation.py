"""Atomic reservation of explicitly authorized recovery probes."""

import json
import math

from .api_recovery_schedule import RecoverySchedule
from .api_recovery_policy import RECOVERABLE_REASONS
from .recovery_budget import (
    ProbeBudget,
    admit_paid_probe,
    usage_snapshot,
)

GENERATION = "api_recovery:generation"
BINDING = "api_recovery:reservation"

MAX_PROBE_BYTES = 4096

FINAL_STATUSES = frozenset({
    "ok",
    "auth",
    "quota",
    "rate_limit",
    "upstream",
    "ambiguous",
    "model_unverified",
    "cancelled",
})


class RecoveryReservation:
    def __init__(self, store):
        self.store = store
        self.schedule = RecoverySchedule(store)

    def reserve(
        self,
        ticket,
        *,
        daily_limit,
        probe_limit=0,
        authorized=False,
        security_blocked=True,
        emergency_stop=True,
        request_bytes=0,
        manual=False,
        enforce_persisted_safety=False,
    ):
        if type(manual) is not bool:
            raise ValueError("invalid_manual_flag")
        if type(enforce_persisted_safety) is not bool:
            raise ValueError("invalid_safety_flag")

        if not isinstance(ticket, dict):
            raise ValueError("invalid_ticket")

        if (
            type(request_bytes) is not int
            or not 1 <= request_bytes <= MAX_PROBE_BYTES
        ):
            raise ValueError("invalid_request_size")

        now = self.store.clock()

        with self.store.tx() as c:
            if enforce_persisted_safety:
                from .recovery_safety import recovery_locks
                locks = recovery_locks(self.store, c)
                if any(locks.values()):
                    raise ValueError("safety_blocked")

            state = self.schedule.load(c)

            if not state or not state["lease"]:
                raise ValueError("probe_not_claimed")

            if any(
                ticket.get(key) != state[key]
                for key in (
                    "generation", "lease", "reason"
                )
            ):
                raise ValueError("invalid_ticket")

            if now >= state["lease_until"]:
                raise ValueError("probe_expired")

            if not self.store.api_blocked(c, now):
                raise ValueError("gate_open")

            reason = self.store.value(c, "api_reason")

            if (
                reason != state["reason"]
                or reason not in RECOVERABLE_REASONS
            ):
                raise ValueError("block_changed")

            generation = self.store.value(
                c, GENERATION
            )

            if not generation:
                raise ValueError("generation_missing")

            if (
                ticket.get("block_generation") != generation
                or state["block_generation"] != generation
            ):
                raise ValueError("block_changed")

            previous = self.store.value(
                c, BINDING
            )

            if previous:
                binding = json.loads(previous)

                if binding["lease"] == state["lease"]:
                    raise ValueError("duplicate_reservation")

                row = c.execute(
                    "SELECT status FROM api_requests "
                    "WHERE id=?",
                    (binding["request_id"],),
                ).fetchone()

                if row is None or row["status"] == "reserved":
                    raise ValueError("previous_probe_unresolved")

            if c.execute(
                "SELECT 1 FROM tasks "
                "WHERE status='running'"
            ).fetchone():
                raise ValueError("task_running")

            usage = usage_snapshot(
                c, now, daily_limit
            )

            # Match Store.reserve's conservative
            # handling of future-dated requests.
            daily_used = c.execute(
                "SELECT count(*) FROM api_requests "
                "WHERE started>=?",
                (now-now%86400,),
            ).fetchone()[0]

            probes_used = c.execute(
                "SELECT count(*) FROM api_requests "
                "WHERE purpose='recovery_probe' "
                "AND started>=?",
                (now-now%86400,),
            ).fetchone()[0]

            allowed, why = admit_paid_probe(
                ProbeBudget(
                    authorized=authorized,
                    daily_limit=daily_limit,
                    daily_used=daily_used,
                    probe_limit=probe_limit,
                    probes_used=probes_used,
                    operator_paused=(
                        self.store.value(
                            c, "paused", "0"
                        ) != "0"
                    ),
                    emergency_stop=emergency_stop,
                    security_blocked=security_blocked,
                )
            )

            if not allowed:
                raise ValueError(why)

            request_id = c.execute(
                """
                INSERT INTO api_requests(
                    task_id,session_id,purpose,
                    started,request_bytes
                ) VALUES(NULL,NULL,?,?,?)
                """,
                (
                    "recovery_probe",
                    now,
                    request_bytes,
                ),
            ).lastrowid

            binding = {
                "request_id": request_id,
                "lease": state["lease"],
                "schedule_generation": state["generation"],
                "block_generation": generation,
                "reason": reason,
                "created": now,
            }

            self.store.put(
                c, BINDING,
                json.dumps(
                    binding,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
            )

            if manual:
                from .recovery_requests import acknowledge_request
                acknowledge_request(self.store, c, generation)

            return binding

    def complete(self, binding, status, usage=None):
        if status not in FINAL_STATUSES:
            raise ValueError("invalid_probe_status")

        if not isinstance(binding, dict):
            return False

        usage = usage if isinstance(usage, dict) else {}

        def number(key):
            value = usage.get(key)
            if type(value) is int and 0 <= value < 2**63:
                return value
            return None

        with self.store.tx() as c:
            raw = self.store.value(c, BINDING)

            if not raw or json.loads(raw) != binding:
                return False

            result = c.execute(
                """
                UPDATE api_requests
                SET status=?,input_tokens=?,output_tokens=?
                WHERE id=? AND purpose='recovery_probe'
                AND status='reserved'
                """,
                (
                    status,
                    number("input_tokens"),
                    number("output_tokens"),
                    binding["request_id"],
                ),
            )

            return result.rowcount == 1

    def recover_interrupted(self):
        """Call only under the exclusive controller lock."""
        with self.store.tx() as c:
            result = c.execute(
                """
                UPDATE api_requests SET status='ambiguous'
                WHERE purpose='recovery_probe'
                AND status='reserved'
                """
            )

            return result.rowcount
