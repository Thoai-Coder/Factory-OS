import sqlite3
import unittest
from dataclasses import replace

from ai_factory.recovery_budget import (
    ProbeBudget,
    admit_paid_probe,
    usage_snapshot,
    utc_day_start,
)


class RecoveryBudgetTests(unittest.TestCase):
    def setUp(self):
        self.ready = ProbeBudget(
            authorized=True,
            daily_limit=120,
            daily_used=10,
            probe_limit=3,
            probes_used=0,
            operator_paused=False,
            emergency_stop=False,
            security_blocked=False,
        )

    def allowed(self, **changes):
        return admit_paid_probe(
            replace(self.ready, **changes)
        )[0]

    def test_default_denied(self):
        self.assertFalse(
            admit_paid_probe(ProbeBudget())[0]
        )

    def test_authorized_budget(self):
        self.assertTrue(self.allowed())

    def test_no_authorization(self):
        self.assertFalse(
            self.allowed(authorized=False)
        )

    def test_pause(self):
        self.assertFalse(
            self.allowed(operator_paused=True)
        )

    def test_emergency_stop(self):
        self.assertFalse(
            self.allowed(emergency_stop=True)
        )

    def test_security_block(self):
        self.assertFalse(
            self.allowed(security_blocked=True)
        )

    def test_daily_budget_exhausted(self):
        self.assertFalse(
            self.allowed(daily_used=120)
        )

    def test_daily_budget_exceeded(self):
        self.assertFalse(
            self.allowed(daily_used=121)
        )

    def test_last_daily_request(self):
        self.assertTrue(
            self.allowed(daily_used=119)
        )

    def test_probe_budget_exhausted(self):
        self.assertFalse(
            self.allowed(probes_used=3)
        )

    def test_last_probe(self):
        self.assertTrue(
            self.allowed(probes_used=2)
        )

    def test_zero_probe_budget(self):
        self.assertFalse(
            self.allowed(probe_limit=0)
        )

    def test_hard_probe_cap(self):
        self.assertFalse(
            self.allowed(probe_limit=4)
        )

    def test_negative_budget(self):
        self.assertFalse(
            self.allowed(daily_used=-1)
        )

    def test_invalid_boolean(self):
        self.assertFalse(
            self.allowed(authorized="yes")
        )

    def test_invalid_integer(self):
        self.assertFalse(
            self.allowed(probe_limit=True)
        )


class UsageSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)

        self.conn.execute(
            """
            CREATE TABLE api_requests(
                purpose TEXT,
                started REAL,
                status TEXT,
                input_tokens INTEGER,
                output_tokens INTEGER
            )
            """
        )

        self.now = 1800000000
        self.start = utc_day_start(self.now)

    def add(self, purpose="work",
            status="ok", started=None,
            input_tokens=10, output_tokens=5):

        self.conn.execute(
            "INSERT INTO api_requests "
            "VALUES(?,?,?,?,?)",
            (
                purpose,
                self.now if started is None else started,
                status,
                input_tokens,
                output_tokens,
            ),
        )

    def snapshot(self, limit=120):
        return usage_snapshot(
            self.conn, self.now, limit
        )

    def test_empty_usage(self):
        self.assertEqual(
            self.snapshot()["requests"], 0
        )

    def test_all_statuses_counted(self):
        for status in (
            "ok", "reserved",
            "ambiguous", "error",
        ):
            self.add(status=status)

        self.assertEqual(
            self.snapshot()["requests"], 4
        )

    def test_probe_counted_in_daily_budget(self):
        self.add(purpose="recovery_probe")

        data = self.snapshot()

        self.assertEqual(data["requests"], 1)
        self.assertEqual(data["probes"], 1)
        self.assertEqual(data["remaining"], 119)

    def test_ambiguous_probe_counted(self):
        self.add(
            purpose="recovery_probe",
            status="ambiguous",
            input_tokens=None,
            output_tokens=None,
        )

        data = self.snapshot()

        self.assertEqual(data["probes"], 1)
        self.assertEqual(
            data["unknown_usage_requests"], 1
        )

    def test_known_token_usage(self):
        self.add()
        self.add()

        data = self.snapshot()

        self.assertEqual(
            data["known_input_tokens"], 20
        )
        self.assertEqual(
            data["known_output_tokens"], 10
        )

    def test_previous_day_excluded(self):
        self.add(started=self.start-1)
        self.add(started=self.start)

        self.assertEqual(
            self.snapshot()["requests"], 1
        )

    def test_next_day_excluded(self):
        self.add(started=self.start+86400)

        self.assertEqual(
            self.snapshot()["requests"], 0
        )

    def test_budget_threshold(self):
        for _ in range(9):
            self.add()

        self.assertEqual(
            self.snapshot(10)["threshold"], 90
        )

    def test_remaining_never_negative(self):
        self.add()
        self.add()

        self.assertEqual(
            self.snapshot(1)["remaining"], 0
        )

    def test_invalid_limit(self):
        with self.assertRaises(ValueError):
            self.snapshot(0)
