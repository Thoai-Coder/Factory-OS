import unittest
from dataclasses import replace

from ai_factory.api_recovery_policy import (
    RecoveryState,
    recovery_decision,
    task_can_resume,
    budget_threshold,
    probe_interval,
    alert_message,
)

class RecoveryPolicyTests(unittest.TestCase):
    def setUp(self):
        self.ready = RecoveryState(
            reason="quota",
            operator_paused=False,
            emergency_stop=False,
            security_blocked=False,
            approval_pending=False,
            budget_available=True,
            credential_valid=True,
            model_ready=True,
            evidence_fresh=True,
            same_block_generation=True,
            automatic_recovery_enabled=True,
        )

    def test_default_fail_closed(self):
        self.assertFalse(
            recovery_decision(RecoveryState("quota"))[0]
        )

    def test_quota_recovery(self):
        self.assertTrue(recovery_decision(self.ready)[0])

    def test_auth_recovery(self):
        self.assertTrue(recovery_decision(
            replace(self.ready, reason="auth")
        )[0])

    def test_balance_recovery(self):
        self.assertTrue(recovery_decision(
            replace(self.ready, reason="balance")
        )[0])

    def test_operator_pause(self):
        self.assertFalse(recovery_decision(
            replace(self.ready, operator_paused=True)
        )[0])

    def test_emergency_stop(self):
        self.assertFalse(recovery_decision(
            replace(self.ready, emergency_stop=True)
        )[0])

    def test_security_block(self):
        self.assertFalse(recovery_decision(
            replace(self.ready, security_blocked=True)
        )[0])

    def test_approval_block(self):
        self.assertFalse(recovery_decision(
            replace(self.ready, approval_pending=True)
        )[0])

    def test_budget_unavailable(self):
        self.assertFalse(recovery_decision(
            replace(self.ready, budget_available=False)
        )[0])

    def test_internal_budget_not_auto_unlocked(self):
        self.assertFalse(recovery_decision(
            replace(self.ready, reason="budget")
        )[0])

    def test_invalid_credentials(self):
        self.assertFalse(recovery_decision(
            replace(self.ready, credential_valid=False)
        )[0])

    def test_model_not_ready(self):
        self.assertFalse(recovery_decision(
            replace(self.ready, model_ready=False)
        )[0])

    def test_stale_evidence(self):
        self.assertFalse(recovery_decision(
            replace(self.ready, evidence_fresh=False)
        )[0])

    def test_changed_block(self):
        self.assertFalse(recovery_decision(
            replace(self.ready, same_block_generation=False)
        )[0])

    def test_disabled(self):
        self.assertFalse(recovery_decision(
            replace(self.ready, automatic_recovery_enabled=False)
        )[0])

    def test_unknown_reason(self):
        self.assertFalse(recovery_decision(
            replace(self.ready, reason="unknown")
        )[0])

    def test_invalid_boolean(self):
        self.assertFalse(recovery_decision(
            replace(self.ready, model_ready="yes")
        )[0])

    def test_budget_thresholds(self):
        for used,expected in (
            (0,0),(49,0),(50,50),
            (74,50),(75,75),(89,75),
            (90,90),(99,90),(100,100),(101,100),
        ):
            self.assertEqual(
                budget_threshold(used,100), expected
            )

    def test_invalid_budget(self):
        for used,limit in ((-1,100),(1,0),(1,-1)):
            with self.assertRaises(ValueError):
                budget_threshold(used,limit)

    def test_probe_schedule(self):
        for elapsed,expected in (
            (0,300),(899,300),(900,900),
            (3599,900),(3600,1800),
            (86399,1800),(86400,3600),
        ):
            self.assertEqual(
                probe_interval(elapsed),expected
            )

    def test_task_eligible(self):
        self.assertTrue(task_can_resume(
            status="api_wait",desired="",
            attempts=2,allowance=4,
            api_only_block=True,
        ))

    def test_task_attempts_exhausted(self):
        self.assertFalse(task_can_resume(
            status="api_wait",desired="",
            attempts=4,allowance=4,
            api_only_block=True,
        ))

    def test_task_paused(self):
        self.assertFalse(task_can_resume(
            status="paused",desired="",
            attempts=2,allowance=4,
            api_only_block=True,
        ))

    def test_task_operator_request(self):
        self.assertFalse(task_can_resume(
            status="api_wait",desired="pause",
            attempts=2,allowance=4,
            api_only_block=True,
        ))

    def test_non_api_block(self):
        self.assertFalse(task_can_resume(
            status="blocked",desired="",
            attempts=2,allowance=4,
            api_only_block=False,
        ))

    def test_owner_alert(self):
        self.assertTrue(alert_message("quota")[3])
        self.assertTrue(alert_message("auth")[3])

    def test_transient_alert(self):
        self.assertFalse(alert_message("rate_limit")[3])

    def test_unknown_alert(self):
        self.assertTrue(alert_message("unknown")[3])
