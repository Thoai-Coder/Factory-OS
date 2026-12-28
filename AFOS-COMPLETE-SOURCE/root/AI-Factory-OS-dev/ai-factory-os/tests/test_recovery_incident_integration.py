import ast
import json
import sqlite3
import unittest
from pathlib import Path

from ai_factory.recovery_incident import (
    GENERATION,
    PREFIX,
    bind_task_incident,
)
from ai_factory.recovery_tasks import resume_eligible_tasks
from ai_factory import recovery_transaction


class FixtureStore:
    blocked = False

    def clock(self):
        return 1000

    def api_blocked(self, c, now):
        return self.blocked

    def value(self, c, key, default=""):
        row = c.execute(
            "SELECT value FROM settings WHERE key=?",
            (key,),
        ).fetchone()
        return row[0] if row else default

    def put(self, c, key, value):
        c.execute(
            "INSERT OR REPLACE INTO settings VALUES (?,?)",
            (key, str(value)),
        )

    def event(self, c, task, kind, message, notify):
        c.execute(
            "INSERT INTO events VALUES (?,?,?)",
            (task, kind, int(notify)),
        )


class RecoveryIncidentIntegrationTests(unittest.TestCase):

    def setUp(self):
        self.c = sqlite3.connect(":memory:")
        self.c.row_factory = sqlite3.Row
        self.addCleanup(self.c.close)

        self.c.executescript("""
            CREATE TABLE settings (
                key TEXT PRIMARY KEY, value TEXT
            );

            CREATE TABLE projects (
                id INTEGER PRIMARY KEY, active INTEGER
            );

            CREATE TABLE tasks (
                id INTEGER PRIMARY KEY,
                project_id INTEGER,
                status TEXT,
                desired TEXT,
                reason TEXT,
                attempts INTEGER,
                allowance INTEGER,
                parent INTEGER,
                available REAL
            );

            CREATE TABLE events (
                task_id INTEGER,
                kind TEXT,
                notify INTEGER
            );

            INSERT INTO projects VALUES (1,1);

            INSERT INTO tasks VALUES
                (1,1,'running','','quota',1,3,NULL,0);

            INSERT INTO tasks VALUES
                (2,1,'blocked','','quota',1,3,NULL,0);
        """)

        self.store = FixtureStore()
        self.generation = "a" * 32

        self.store.put(
            self.c, GENERATION, self.generation
        )

        self.store.blocked = True

        self.assertTrue(bind_task_incident(
            self.store, self.c, 1, "quota"
        ))

        self.c.execute(
            "UPDATE tasks SET status='blocked' WHERE id=1"
        )

        self.store.blocked = False

    def resume(self, generation=None):
        return resume_eligible_tasks(
            self.store,
            self.c,
            1000,
            require_incident=True,
            incident_generation=(
                self.generation
                if generation is None else generation
            ),
        )

    def task(self, task_id):
        return self.c.execute(
            "SELECT * FROM tasks WHERE id=?",
            (task_id,),
        ).fetchone()

    def test_matching_incident_resumes(self):
        self.assertEqual(self.resume(), [1])
        self.assertEqual(self.task(1)["status"], "queued")

    def test_unbound_task_remains_blocked(self):
        self.resume()
        self.assertEqual(self.task(2)["status"], "blocked")

    def test_stale_incident_denied(self):
        self.assertEqual(self.resume("b" * 32), [])
        self.assertEqual(self.task(1)["status"], "blocked")

    def test_attempts_preserved(self):
        before = self.task(1)
        self.resume()
        after = self.task(1)
        self.assertEqual(after["attempts"], before["attempts"])
        self.assertEqual(after["allowance"], before["allowance"])

    def test_binding_consumed(self):
        self.resume()
        self.assertEqual(
            self.store.value(self.c, PREFIX + "1"), ""
        )

    def test_repeat_does_not_duplicate_event(self):
        self.assertEqual(self.resume(), [1])
        self.assertEqual(self.resume(), [])
        count = self.c.execute(
            "SELECT COUNT(*) FROM events "
            "WHERE kind='task_api_resumed'"
        ).fetchone()[0]
        self.assertEqual(count, 1)

    def test_paused_system_denied(self):
        self.store.put(self.c, "paused", 1)
        self.assertEqual(self.resume(), [])

    def test_exhausted_attempts_denied(self):
        self.c.execute(
            "UPDATE tasks SET attempts=allowance WHERE id=1"
        )
        self.assertEqual(self.resume(), [])

    def test_inactive_project_denied(self):
        self.c.execute("UPDATE projects SET active=0")
        self.assertEqual(self.resume(), [])

    def test_changed_reason_denied(self):
        self.c.execute(
            "UPDATE tasks SET reason='auth' WHERE id=1"
        )
        self.assertEqual(self.resume(), [])

    def test_owner_paused_task_denied(self):
        self.c.execute(
            "UPDATE tasks SET status='paused' WHERE id=1"
        )
        self.assertEqual(self.resume(), [])

    def test_cancel_requested_denied(self):
        self.c.execute(
            "UPDATE tasks SET desired='cancel' WHERE id=1"
        )
        self.assertEqual(self.resume(), [])

    def test_transaction_requires_incident(self):
        source = Path(
            recovery_transaction.__file__
        ).read_text()

        tree = ast.parse(source)

        calls = [
            n for n in ast.walk(tree)
            if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id == "resume_eligible_tasks"
        ]

        strict = [
            n for n in calls
            if any(
                k.arg == "require_incident"
                and isinstance(k.value, ast.Constant)
                and k.value.value is True
                for k in n.keywords
            )
        ]

        self.assertEqual(len(strict), 1)

        keywords = {
            k.arg: k.value for k in strict[0].keywords
        }

        self.assertIsInstance(
            keywords["incident_generation"], ast.Name
        )
        self.assertEqual(
            keywords["incident_generation"].id,
            "generation",
        )


if __name__ == "__main__":
    unittest.main()
