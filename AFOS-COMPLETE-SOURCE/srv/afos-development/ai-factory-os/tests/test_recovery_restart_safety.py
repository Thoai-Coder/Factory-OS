import tempfile
import unittest

from ai_factory.store import Store


class RecoveryRestartSafetyTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.now = 1800000000

        self.store = Store(
            self.tmp.name,
            clock=lambda: self.now,
        )

        with self.store.tx() as c:
            for key in (
                "recovery:emergency_stop",
                "recovery:security_blocked",
                "recovery:approval_pending",
            ):
                self.store.put(c, key, 0)

    def reopen(self):
        return Store(
            self.tmp.name,
            clock=lambda: self.now,
        )

    def stopall(self):
        with self.store.tx() as c:
            self.store.control_in_tx(c, "stopall")

    def test_emergency_stop_persisted(self):
        self.stopall()

        self.assertEqual(
            self.store.setting(
                "recovery:emergency_stop"
            ),
            "1",
        )

    def test_emergency_stop_after_restart(self):
        self.stopall()

        reopened = self.reopen()

        self.assertEqual(
            reopened.setting(
                "recovery:emergency_stop"
            ),
            "1",
        )

    def test_recovery_does_not_unlock_emergency(self):
        self.stopall()

        reopened = self.reopen()
        reopened.recover()

        self.assertEqual(
            reopened.setting(
                "recovery:emergency_stop"
            ),
            "1",
        )

    def test_global_pause_preserved(self):
        self.stopall()

        reopened = self.reopen()
        reopened.recover()

        self.assertEqual(
            reopened.setting("paused"),
            "1",
        )

    def test_normal_resume_does_not_unlock_probe(self):
        self.stopall()

        with self.store.tx() as c:
            self.store.control_in_tx(c, "resume")

        self.assertEqual(
            self.store.setting(
                "recovery:emergency_stop"
            ),
            "1",
        )

    def test_security_block_preserved(self):
        with self.store.tx() as c:
            self.store.put(
                c, "recovery:security_blocked", 1
            )

        reopened = self.reopen()
        reopened.recover()

        self.assertEqual(
            reopened.setting(
                "recovery:security_blocked"
            ),
            "1",
        )

    def test_approval_block_preserved(self):
        with self.store.tx() as c:
            self.store.put(
                c, "recovery:approval_pending", 1
            )

        reopened = self.reopen()
        reopened.recover()

        self.assertEqual(
            reopened.setting(
                "recovery:approval_pending"
            ),
            "1",
        )

    def test_auth_gate_survives_restart(self):
        with self.store.tx() as c:
            self.store.put(c, "api_reason", "auth")
            self.store.put(c, "api_until", 0)

        reopened = self.reopen()
        reopened.recover()

        with reopened.tx() as c:
            self.assertTrue(
                reopened.api_blocked(c, self.now)
            )

    def test_quota_gate_survives_restart(self):
        with self.store.tx() as c:
            self.store.put(c, "api_reason", "quota")
            self.store.put(c, "api_until", 0)

        reopened = self.reopen()
        reopened.recover()

        with reopened.tx() as c:
            self.assertTrue(
                reopened.api_blocked(c, self.now)
            )

    def test_reserved_probe_remains_charged(self):
        with self.store.tx() as c:
            c.execute("""
                INSERT INTO api_requests(
                    task_id, session_id, purpose,
                    started, request_bytes
                )
                VALUES(NULL,NULL,?,?,?)
            """, (
                "recovery_probe",
                self.now,
                128,
            ))

        reopened = self.reopen()
        reopened.recover()

        rows = reopened.read("""
            SELECT purpose,status,request_bytes
            FROM api_requests
        """)

        self.assertEqual(len(rows), 1)
        self.assertEqual(
            rows[0]["purpose"], "recovery_probe"
        )
        self.assertEqual(
            rows[0]["status"], "ambiguous"
        )
        self.assertEqual(
            rows[0]["request_bytes"], 128
        )

    def test_recovery_is_idempotent(self):
        self.stopall()

        reopened = self.reopen()

        reopened.recover()
        reopened.recover()

        self.assertEqual(
            reopened.setting(
                "recovery:emergency_stop"
            ),
            "1",
        )

    def test_restart_does_not_create_api_requests(self):
        self.stopall()

        reopened = self.reopen()
        reopened.recover()

        self.assertEqual(
            reopened.read(
                "SELECT COUNT(*) AS n FROM api_requests"
            )[0]["n"],
            0,
        )


if __name__ == "__main__":
    unittest.main()
