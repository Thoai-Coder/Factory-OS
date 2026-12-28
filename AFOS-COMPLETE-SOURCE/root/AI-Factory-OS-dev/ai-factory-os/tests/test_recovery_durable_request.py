import sqlite3
import unittest
from contextlib import contextmanager

from ai_factory.recovery_requests import (
    load_request,
    save_request,
    take_request,
    acknowledge_request,
)


class FixtureStore:

    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute(
            "CREATE TABLE settings "
            "(key TEXT PRIMARY KEY, value TEXT)"
        )
        self.conn.commit()
        self.now = 1000
        self.blocked = True

    @contextmanager
    def tx(self):
        with self.conn:
            yield self.conn

    def clock(self):
        return self.now

    def api_blocked(self, conn, now):
        return self.blocked

    def value(self, conn, key, default=""):
        row = conn.execute(
            "SELECT value FROM settings WHERE key=?",
            (key,),
        ).fetchone()
        return row[0] if row else default

    def put(self, conn, key, value):
        conn.execute(
            "INSERT OR REPLACE INTO settings VALUES (?,?)",
            (key, str(value)),
        )


class DurableRequestTests(unittest.TestCase):

    def setUp(self):
        self.store = FixtureStore()
        self.addCleanup(self.store.conn.close)
        self.generation = "a" * 32

        with self.store.tx() as c:
            self.store.put(
                c, "api_recovery:generation",
                self.generation,
            )
            save_request(self.store, c, {
                "generation": self.generation,
                "created": 1000,
                "pending": True,
            })

    def pending(self):
        with self.store.tx() as c:
            return load_request(self.store, c)["pending"]

    def test_peek_preserves_request(self):
        self.assertTrue(
            take_request(self.store, consume=False)
        )
        self.assertTrue(self.pending())

    def test_repeat_peek_preserves_request(self):
        for _ in range(5):
            self.assertTrue(
                take_request(self.store, consume=False)
            )
        self.assertTrue(self.pending())

    def test_acknowledgement_consumes(self):
        with self.store.tx() as c:
            self.assertTrue(acknowledge_request(
                self.store, c, self.generation
            ))
        self.assertFalse(self.pending())

    def test_wrong_generation_denied(self):
        with self.store.tx() as c:
            self.assertFalse(acknowledge_request(
                self.store, c, "b" * 32
            ))
        self.assertTrue(self.pending())

    def test_acknowledgement_idempotent(self):
        with self.store.tx() as c:
            self.assertTrue(acknowledge_request(
                self.store, c, self.generation
            ))
            self.assertFalse(acknowledge_request(
                self.store, c, self.generation
            ))

    def test_rollback_preserves_request(self):
        with self.assertRaises(RuntimeError):
            with self.store.tx() as c:
                acknowledge_request(
                    self.store, c, self.generation
                )
                raise RuntimeError("rollback")
        self.assertTrue(self.pending())

    def test_expired_request_discarded(self):
        self.store.now = 2000
        self.assertFalse(
            take_request(self.store, consume=False)
        )
        self.assertFalse(self.pending())

    def test_paused_request_denied(self):
        with self.store.tx() as c:
            self.store.put(c, "paused", 1)
        self.assertFalse(
            take_request(self.store, consume=False)
        )

    def test_open_gate_denied(self):
        self.store.blocked = False
        self.assertFalse(
            take_request(self.store, consume=False)
        )

    def test_legacy_consume_preserved(self):
        self.assertTrue(take_request(self.store))
        self.assertFalse(self.pending())

    def test_invalid_flag_denied(self):
        self.assertFalse(
            take_request(self.store, consume="false")
        )
        self.assertTrue(self.pending())

    def test_changed_incident_denied(self):
        with self.store.tx() as c:
            self.store.put(
                c, "api_recovery:generation",
                "b" * 32,
            )
        self.assertFalse(
            take_request(self.store, consume=False)
        )
        self.assertFalse(self.pending())


if __name__ == "__main__":
    unittest.main()
