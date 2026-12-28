import tempfile
import unittest

from ai_factory.store import Store
from ai_factory.recovery_safety import (
    SECURITY_KEY,
    record_security_failure,
    recovery_locks,
)


class SecurityFirstAlertTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)

    def alerts(self, conn):
        return conn.execute(
            "SELECT COUNT(*) FROM events "
            "WHERE kind='security_violation'"
        ).fetchone()[0]

    def test_default_lock_remains_closed(self):
        with self.store.tx() as c:
            self.assertTrue(
                recovery_locks(self.store, c)["security_blocked"]
            )

    def test_first_incident_notifies(self):
        with self.store.tx() as c:
            before = self.alerts(c)
            self.assertTrue(record_security_failure(
                self.store, c, None, "secret_export_denied"
            ))
            self.assertEqual(self.alerts(c), before + 1)
            self.assertEqual(
                self.store.value(c, SECURITY_KEY), "1"
            )

    def test_repeated_incident_deduplicated(self):
        with self.store.tx() as c:
            record_security_failure(
                self.store, c, None, "security_violation"
            )
            before = self.alerts(c)
            record_security_failure(
                self.store, c, None, "security_violation"
            )
            self.assertEqual(self.alerts(c), before)

    def test_new_incident_after_review(self):
        with self.store.tx() as c:
            self.store.put(c, SECURITY_KEY, 0)
            before = self.alerts(c)
            record_security_failure(
                self.store, c, None, "workspace_integrity"
            )
            self.assertEqual(self.alerts(c), before + 1)
            self.assertTrue(
                recovery_locks(self.store, c)["security_blocked"]
            )

    def test_non_security_error_ignored(self):
        with self.store.tx() as c:
            before = self.alerts(c)
            self.assertFalse(record_security_failure(
                self.store, c, None, "rate_limit"
            ))
            self.assertEqual(self.alerts(c), before)

    def test_lock_persists_after_reopen(self):
        with self.store.tx() as c:
            record_security_failure(
                self.store, c, None, "security_violation"
            )

        reopened = Store(self.tmp.name)

        with reopened.tx() as c:
            self.assertTrue(
                recovery_locks(reopened, c)["security_blocked"]
            )
            before = self.alerts(c)
            record_security_failure(
                reopened, c, None, "security_violation"
            )
            self.assertEqual(self.alerts(c), before)


if __name__ == "__main__":
    unittest.main()
