import unittest

from ai_factory.recovery_config import RecoveryConfig
from ai_factory.api_recovery_policy import (
    RecoveryState,
    recovery_decision,
    probe_interval,
    BUDGET_THRESHOLDS,
)
from ai_factory.recovery_budget import (
    ProbeBudget,
    admit_paid_probe,
)
from ai_factory.telegram_commands import menu


class PackageDReleaseSafetyTests(unittest.TestCase):

    def test_recovery_disabled_by_default(self):
        config = RecoveryConfig()
        self.assertFalse(config.enabled)

    def test_paid_probe_disabled_by_default(self):
        config = RecoveryConfig()
        self.assertFalse(config.paid_probe_authorized)
        self.assertEqual(
            config.max_paid_probes_per_day, 0
        )

    def test_recovery_defaults_fail_closed(self):
        state = RecoveryState(reason="quota")
        allowed, _ = recovery_decision(state)
        self.assertFalse(allowed)

    def test_probe_defaults_fail_closed(self):
        result = admit_paid_probe(ProbeBudget())
        allowed = result[0] if isinstance(
            result, tuple
        ) else result
        self.assertIs(allowed, False)

    def test_budget_thresholds(self):
        self.assertEqual(
            tuple(BUDGET_THRESHOLDS),
            (50, 75, 90, 100),
        )

    def test_probe_backoff(self):
        self.assertEqual(probe_interval(0), 300)
        self.assertEqual(probe_interval(900), 900)
        self.assertEqual(probe_interval(3600), 1800)
        self.assertEqual(probe_interval(86400), 3600)

    def test_telegram_command_menu(self):
        commands = {
            item["command"] for item in menu()
        }

        required = {
            "start", "help", "status", "server",
            "health", "tasks", "projects",
            "alerts", "api_check", "budget",
            "blocked", "retry", "resolve",
            "notifications", "report",
            "pause", "resume", "stopall", "safety",
        }

        self.assertTrue(
            required.issubset(commands),
            required - commands,
        )

    def test_menu_has_no_invalid_slash_command(self):
        for item in menu():
            self.assertRegex(
                item["command"], r"^[a-z0-9_]{1,32}$"
            )


if __name__ == "__main__":
    unittest.main()
