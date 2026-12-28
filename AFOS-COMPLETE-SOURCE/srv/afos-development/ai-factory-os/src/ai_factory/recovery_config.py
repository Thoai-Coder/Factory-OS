"""Strict recovery configuration.

Disabled by default. No implicit paid authorization.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class RecoveryConfig:
    enabled: bool = False
    paid_probe_authorized: bool = False
    max_paid_probes_per_day: int = 0

    def __post_init__(self):
        if type(self.enabled) is not bool:
            raise ValueError("invalid_enabled")

        if type(self.paid_probe_authorized) is not bool:
            raise ValueError("invalid_authorization")

        limit = self.max_paid_probes_per_day

        if type(limit) is not int or not 0 <= limit <= 3:
            raise ValueError("invalid_probe_limit")

        if not self.enabled and self.paid_probe_authorized:
            raise ValueError("recovery_disabled")

        if self.paid_probe_authorized and limit == 0:
            raise ValueError("missing_probe_budget")

        if not self.paid_probe_authorized and limit != 0:
            raise ValueError("unauthorized_probe_budget")

    @classmethod
    def from_mapping(cls, values):
        if not isinstance(values, dict):
            raise ValueError("invalid_recovery_config")

        allowed = {
            "enabled",
            "paid_probe_authorized",
            "max_paid_probes_per_day",
        }

        if set(values) - allowed:
            raise ValueError("unknown_recovery_setting")

        return cls(**values)

    def paid_probe_enabled(self):
        return (
            self.enabled
            and self.paid_probe_authorized
            and self.max_paid_probes_per_day > 0
        )
