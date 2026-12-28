import sqlite3
import unittest

from ai_factory.recovery_incident import (
    GENERATION,
    PREFIX,
    bind_task_incident,
    matches_incident,
    clear_task_incident,
    valid_generation,
)


class FixtureStore:
    def __init__(self):
        self.blocked = True

    def clock(self):
        return 1000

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


class RecoveryIncidentTests(unittest.TestCase):

    def setUp(self):
        self.c = sqlite3.connect(":memory:")
        self.addCleanup(self.c.close)
        self.c.row_factory = sqlite3.Row

        self.c.executescript("""
            CREATE TABLE settings (
                key TEXT PRIMARY KEY,
                value TEXT
            );

            CREATE TABLE tasks (
                id INTEGER PRIMARY KEY,
                status TEXT,
                desired TEXT
            );

            INSERT INTO tasks VALUES (1, 'running', '');
            INSERT INTO tasks VALUES (2, 'paused', '');
            INSERT INTO tasks VALUES (3, 'running', 'cancel');
        """)

        self.store = FixtureStore()
        self.generation = "a" * 32
        self.store.put(self.c, GENERATION, self.generation)

    def bind(self, task=1, reason="quota"):
        return bind_task_incident(
            self.store, self.c, task, reason
        )

    def matches(self, task=1, reason="quota", generation=None):
        return matches_incident(
            self.store, self.c, task, reason,
            self.generation if generation is None else generation,
        )

    def test_valid_binding(self):
        self.assertTrue(self.bind())
        self.assertTrue(self.matches())

    def test_wrong_generation(self):
        self.assertTrue(self.bind())
        self.assertFalse(self.matches(generation="b" * 32))

    def test_wrong_reason(self):
        self.assertTrue(self.bind())
        self.assertFalse(self.matches(reason="auth"))

    def test_wrong_task(self):
        self.assertTrue(self.bind())
        self.assertFalse(self.matches(task=2))

    def test_missing_binding(self):
        self.assertFalse(self.matches())

    def test_paused_task(self):
        self.assertFalse(self.bind(task=2))

    def test_cancel_requested(self):
        self.assertFalse(self.bind(task=3))

    def test_missing_task(self):
        self.assertFalse(self.bind(task=99))

    def test_open_gate(self):
        self.store.blocked = False
        self.assertFalse(self.bind())

    def test_security_reason(self):
        self.assertFalse(self.bind(reason="security_violation"))

    def test_invalid_generation(self):
        self.store.put(self.c, GENERATION, "invalid")
        self.assertFalse(self.bind())

    def test_invalid_task_id(self):
        for value in (True, False, 0, -1, "1", None):
            self.assertFalse(self.bind(task=value))

    def test_corrupt_binding(self):
        self.store.put(self.c, PREFIX + "1", "{invalid")
        self.assertFalse(self.matches())

    def test_oversized_binding(self):
        self.store.put(self.c, PREFIX + "1", "x" * 2048)
        self.assertFalse(self.matches())

    def test_clear_binding(self):
        self.assertTrue(self.bind())
        self.assertTrue(clear_task_incident(
            self.store, self.c, 1
        ))
        self.assertFalse(self.matches())

    def test_generation_validation(self):
        self.assertTrue(valid_generation("a" * 32))
        for value in ("", None, True, "z" * 32, "a" * 33):
            self.assertFalse(valid_generation(value))


if __name__ == "__main__":
    unittest.main()
