import tempfile
import unittest

from types import SimpleNamespace

from ai_factory.store import Store
from ai_factory.telegram import Telegram


class TaskControlTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.store = Store(self.tmp.name)

        self.project = self.store.project(
            "fixture", "offline"
        )

        self.cfg = SimpleNamespace(
            owner_id=123,
            max_attempts=3,
            max_requests_per_task=4,
            max_requests_per_day=10,
        )

        self.bot = Telegram.__new__(Telegram)
        self.bot.store = self.store
        self.bot.cfg = self.cfg

        self.consume(
            f"/new {self.project} Develop",
            uid=1,
        )

        self.task = self.store.read(
            "SELECT id FROM tasks"
        )[0]["id"]

        with self.store.tx() as c:
            c.execute(
                "UPDATE tasks SET status='blocked', "
                "reason='verification_failed', "
                "attempts=1 WHERE id=?",
                (self.task,),
            )

            for key in (
                "recovery:emergency_stop",
                "recovery:security_blocked",
                "recovery:approval_pending",
            ):
                self.store.put(c, key, 0)

    def consume(
        self, text, uid=2,
        sender=123, chat=123,
        chat_type="private",
    ):
        self.bot._consume({
            "update_id": uid,
            "message": {
                "from": {"id": sender},
                "chat": {
                    "id": chat,
                    "type": chat_type,
                },
                "text": text,
            },
        })

    def row(self):
        return self.store.read(
            "SELECT * FROM tasks WHERE id=?",
            (self.task,),
        )[0]

    def retry(self):
        self.consume(f"/retry {self.task}")

    def setting(self, key, value):
        with self.store.tx() as c:
            self.store.put(c, key, value)

    def reason(self, reason):
        with self.store.tx() as c:
            c.execute(
                "UPDATE tasks SET reason=? WHERE id=?",
                (reason, self.task),
            )

    def test_retry_eligible_task(self):
        self.retry()
        self.assertEqual(
            self.row()["status"], "queued"
        )

    def test_attempts_preserved(self):
        original = self.row()
        self.retry()

        for key in (
            "id", "attempts", "allowance",
            "rotations", "repairs", "last_hash",
        ):
            self.assertEqual(
                self.row()[key], original[key]
            )

    def test_exhausted_attempts(self):
        with self.store.tx() as c:
            c.execute(
                "UPDATE tasks SET attempts=allowance"
            )

        original = self.row()
        self.retry()
        self.assertEqual(self.row(), original)

    def test_paused(self):
        self.setting("paused", 1)
        original = self.row()
        self.retry()
        self.assertEqual(self.row(), original)

    def test_emergency_stop(self):
        self.setting("recovery:emergency_stop", 1)
        original = self.row()
        self.retry()
        self.assertEqual(self.row(), original)

    def test_security_block(self):
        self.setting("recovery:security_blocked", 1)
        original = self.row()
        self.retry()
        self.assertEqual(self.row(), original)

    def test_approval_block(self):
        self.setting("recovery:approval_pending", 1)
        original = self.row()
        self.retry()
        self.assertEqual(self.row(), original)

    def test_api_gate(self):
        self.setting("api_reason", "quota")
        original = self.row()
        self.retry()
        self.assertEqual(self.row(), original)

    def test_security_reason(self):
        self.reason("secret_export_denied")
        original = self.row()
        self.retry()
        self.assertEqual(self.row(), original)

    def test_unknown_reason(self):
        self.reason("unknown_failure")
        original = self.row()
        self.retry()
        self.assertEqual(self.row(), original)

    def test_api_reason_requires_recovery(self):
        self.reason("auth")
        original = self.row()
        self.retry()
        self.assertEqual(self.row(), original)

    def test_unauthorized_owner(self):
        original = self.row()
        self.consume(
            f"/retry {self.task}", sender=999
        )
        self.assertEqual(self.row(), original)

    def test_group_denied(self):
        original = self.row()
        self.consume(
            f"/retry {self.task}",
            chat_type="group",
        )
        self.assertEqual(self.row(), original)

    def test_resolve_is_read_only(self):
        original = self.row()
        self.consume(f"/resolve {self.task}")
        self.assertEqual(self.row(), original)

    def test_resolve_api_guidance(self):
        self.reason("quota")
        self.consume(f"/resolve {self.task}")

        replies = self.store.read(
            "SELECT message FROM events "
            "WHERE kind='telegram_reply' ORDER BY id"
        )

        self.assertIn(
            "/api_check", replies[-1]["message"]
        )

    def test_duplicate_update(self):
        self.retry()
        original = self.row()
        self.retry()
        self.assertEqual(self.row(), original)

    def test_no_api_calls(self):
        self.retry()

        self.assertEqual(
            self.store.read(
                "SELECT * FROM api_requests"
            ),
            [],
        )

    def test_no_new_task(self):
        self.retry()

        self.assertEqual(
            len(self.store.read("SELECT * FROM tasks")),
            1,
        )

    def test_task_budget_exhausted(self):
        with self.store.tx() as c:
            for _ in range(4):
                c.execute("""
                    INSERT INTO api_requests(
                        task_id,purpose,started,
                        request_bytes,status
                    ) VALUES(?,?,?,?,?)
                """, (
                    self.task, "work",
                    self.store.clock(), 100,
                    "ambiguous",
                ))

        original = self.row()
        self.retry()
        self.assertEqual(self.row(), original)

    def test_daily_budget_exhausted(self):
        with self.store.tx() as c:
            for _ in range(10):
                c.execute("""
                    INSERT INTO api_requests(
                        purpose,started,
                        request_bytes,status
                    ) VALUES(?,?,?,?)
                """, (
                    "work", self.store.clock(),
                    100, "ambiguous",
                ))

        original = self.row()
        self.retry()
        self.assertEqual(self.row(), original)

    def test_inactive_project(self):
        with self.store.tx() as c:
            c.execute(
                "UPDATE projects SET active=0"
            )

        original = self.row()
        self.retry()
        self.assertEqual(self.row(), original)

    def test_succeeded_task_not_retried(self):
        with self.store.tx() as c:
            c.execute(
                "UPDATE tasks SET status='succeeded'"
            )

        original = self.row()
        self.retry()
        self.assertEqual(self.row(), original)


if __name__ == "__main__":
    unittest.main()
