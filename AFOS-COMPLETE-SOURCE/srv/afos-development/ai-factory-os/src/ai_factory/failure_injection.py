"""Bounded, offline fault injection for Milestone 0.5 acceptance tests.

The injector has no network, process, database or filesystem side effects by
itself. Production code must receive it explicitly from a test harness. This
keeps fault injection behind an operator boundary and prevents an accidental
environment variable from enabling it in a service.
"""


SCENARIOS = frozenset({
    "worker_crash",
    "process_sigterm",
    "process_sigkill",
    "api_timeout",
    "http_429",
    "http_500",
    "http_502",
    "http_503",
    "network_interruption",
    "database_lock",
    "disk_quota",
    "runtime_quota",
    "interrupted_task",
    "duplicate_task",
    "backup_corruption",
    "restore_failure",
    "recovery_verification",
})


class InjectedFailure(RuntimeError):
    """A named fault raised only after a test explicitly arms it."""

    def __init__(self, scenario):
        self.scenario = scenario
        super().__init__(scenario)


class FailureInjector:
    """One-shot deterministic injector for isolated tests."""

    def __init__(self, scenario=None, *, count=1):
        self._remaining = {}
        if scenario is not None:
            self.arm(scenario, count=count)

    def arm(self, scenario, *, count=1):
        if scenario not in SCENARIOS:
            raise ValueError("unknown_failure_scenario")
        if type(count) is not int or count < 1 or count > 100:
            raise ValueError("invalid_failure_count")
        self._remaining[scenario] = count
        return self

    def trigger(self, scenario):
        if scenario not in SCENARIOS:
            raise ValueError("unknown_failure_scenario")
        remaining = self._remaining.get(scenario, 0)
        if remaining <= 0:
            return False
        if remaining == 1:
            self._remaining.pop(scenario, None)
        else:
            self._remaining[scenario] = remaining - 1
        raise InjectedFailure(scenario)

    def armed(self, scenario):
        if scenario not in SCENARIOS:
            raise ValueError("unknown_failure_scenario")
        return self._remaining.get(scenario, 0)
