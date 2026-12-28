"""Persistent, fail-closed API recovery scheduling."""

import json
import math
import uuid

from .api_recovery_policy import (
    RECOVERABLE_REASONS,
    probe_interval,
)

KEY = "api_recovery:schedule"
LEASE_SECONDS = 180
MIN_MANUAL_INTERVAL = 60

OUTCOMES = frozenset({
    "ready",
    "credential_invalid",
    "quota",
    "rate_limit",
    "unavailable",
    "model_unverified",
    "budget_denied",
    "ambiguous",
    "interrupted",
})


class RecoverySchedule:
    def __init__(self, store):
        self.store = store

    def load(self, conn):
        raw = self.store.value(conn, KEY, "")

        if not raw:
            return None

        if len(raw) > 8192:
            raise ValueError("invalid_recovery_state")

        state = json.loads(raw)

        if not isinstance(state, dict):
            raise ValueError("invalid_recovery_state")

        if state.get("version") != 1:
            raise ValueError("invalid_recovery_version")

        for key in (
            "started", "next_due",
            "last_probe", "lease_until",
        ):
            value = state.get(key)

            if (
                type(value) not in (int, float)
                or not math.isfinite(value)
                or value < 0
            ):
                raise ValueError("invalid_recovery_time")

        for key in (
            "generation", "reason",
            "lease", "outcome", "block_generation",
        ):
            if not isinstance(state.get(key), str):
                raise ValueError("invalid_recovery_state")

        if (
            type(state.get("probes")) is not int
            or state["probes"] < 0
        ):
            raise ValueError("invalid_probe_count")

        return state

    def save(self, conn, state):
        self.store.put(
            conn,
            KEY,
            json.dumps(
                state,
                sort_keys=True,
                separators=(",", ":"),
            ),
        )

    def observe(self, conn, now):
        if not self.store.api_blocked(conn, now):
            return None

        reason = self.store.value(
            conn, "api_reason", ""
        )

        if reason not in RECOVERABLE_REASONS:
            return None

        block_generation = self.store.value(
            conn, "api_recovery:generation"
        )

        if not block_generation:
            return None

        state = self.load(conn)

        if state is not None:
            if (
                state["reason"] == reason
                and state["block_generation"] == block_generation
            ):
                return state

        state = {
            "version": 1,
            "generation": uuid.uuid4().hex,
            "block_generation": block_generation,
            "reason": reason,
            "started": now,
            "next_due": now + 300,
            "last_probe": 0,
            "lease": "",
            "lease_until": 0,
            "probes": 0,
            "outcome": "",
        }

        self.save(conn, state)
        return state

    def claim(
        self,
        *,
        enabled=False,
        manual=False,
    ):
        if enabled is not True:
            return None

        if type(manual) is not bool:
            return None

        now = self.store.clock()

        with self.store.tx() as conn:
            if self.store.value(
                conn, "paused", "0"
            ) == "1":
                return None

            state = self.observe(conn, now)

            if state is None:
                return None

            if state["lease"]:
                if now < state["lease_until"]:
                    return None

                state["lease"] = ""
                state["lease_until"] = 0
                state["outcome"] = "interrupted"
                state["next_due"] = now + probe_interval(
                    max(0, now-state["started"])
                )

                self.save(conn, state)
                return None

            if manual:
                if (
                    state["probes"] > 0
                    and now-state["last_probe"]
                    < MIN_MANUAL_INTERVAL
                ):
                    return None
            elif now < state["next_due"]:
                return None

            state["lease"] = uuid.uuid4().hex
            state["lease_until"] = now + LEASE_SECONDS
            state["last_probe"] = now
            state["probes"] += 1

            self.save(conn, state)

            return {
                "generation": state["generation"],
                "block_generation": state["block_generation"],
                "lease": state["lease"],
                "reason": state["reason"],
            }

    def complete(self, ticket, outcome):
        if outcome not in OUTCOMES:
            raise ValueError("invalid_probe_outcome")

        if not isinstance(ticket, dict):
            return False

        now = self.store.clock()

        with self.store.tx() as conn:
            state = self.load(conn)

            if state is None:
                return False

            if not state["lease"]:
                return False

            for key in (
                "generation", "lease", "reason"
            ):
                if ticket.get(key) != state[key]:
                    return False

            if now >= state["lease_until"]:
                return False

            if (
                ticket.get("block_generation")
                != state["block_generation"]
                or self.store.value(
                    conn, "api_recovery:generation"
                ) != state["block_generation"]
            ):
                return False

            if not self.store.api_blocked(conn, now):
                return False

            if self.store.value(
                conn, "api_reason", ""
            ) != state["reason"]:
                return False

            state["lease"] = ""
            state["lease_until"] = 0
            state["outcome"] = outcome

            state["next_due"] = now + probe_interval(
                max(0, now-state["started"])
            )

            self.save(conn, state)

            # Recording a successful probe does not
            # authorize clearing the API gate.
            return True

    def snapshot(self):
        with self.store.tx() as conn:
            return self.load(conn)
