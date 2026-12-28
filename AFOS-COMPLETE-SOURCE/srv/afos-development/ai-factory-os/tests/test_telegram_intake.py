import tempfile
import unittest

from types import SimpleNamespace
from unittest.mock import patch

from ai_factory.store import Store
from ai_factory.telegram import Telegram
from ai_factory.telegram_intake import (
    handle_intake,
    valid_objective,
)


class IntakeTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.store = Store(self.tmp.name)
        self.project = self.store.project(
            "fixture", "offline test"
        )

        self.cfg = SimpleNamespace(
            owner_id=123,
            max_attempts=3,
        )

        self.bot = Telegram.__new__(Telegram)
        self.bot.cfg = self.cfg
        self.bot.store = self.store

    def consume(
        self, text, uid=1, sender=123,
        chat=123, chat_type="private"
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

    def tasks(self):
        return self.store.read(
            "SELECT * FROM tasks ORDER BY id"
        )

    def select(self):
        self.consume(f"/use {self.project}")

    def test_explicit_project(self):
        self.consume(
            f"/new {self.project} Phat trien phan mem"
        )
        self.assertEqual(len(self.tasks()), 1)
        self.assertEqual(
            self.tasks()[0]["project_id"], self.project
        )

    def test_vietnamese_task(self):
        self.select()
        self.consume("Phát triển phần mềm", uid=2)
        self.assertEqual(
            self.tasks()[0]["objective"],
            "Phát triển phần mềm",
        )

    def test_no_project_selected(self):
        self.consume("Phát triển phần mềm")
        self.assertEqual(self.tasks(), [])

    def test_invalid_project(self):
        self.consume("/new 999999 Develop software")
        self.assertEqual(self.tasks(), [])

    def test_inactive_project(self):
        with self.store.tx() as c:
            c.execute(
                "UPDATE projects SET active=0 WHERE id=?",
                (self.project,),
            )
        self.consume(f"/new {self.project} Develop")
        self.assertEqual(self.tasks(), [])

    def test_wrong_owner(self):
        self.consume(
            f"/new {self.project} Develop",
            sender=999,
        )
        self.assertEqual(self.tasks(), [])

    def test_wrong_chat(self):
        self.consume(
            f"/new {self.project} Develop",
            chat=999,
        )
        self.assertEqual(self.tasks(), [])

    def test_group_denied(self):
        self.consume(
            f"/new {self.project} Develop",
            chat_type="group",
        )
        self.assertEqual(self.tasks(), [])

    def test_duplicate_update(self):
        text = f"/new {self.project} Develop"
        self.consume(text)
        self.consume(text)
        self.assertEqual(len(self.tasks()), 1)

    def test_duplicate_after_reopen(self):
        text = f"/new {self.project} Develop"
        self.consume(text)
        self.bot.store = Store(self.tmp.name)
        self.consume(text)
        self.assertEqual(len(self.tasks()), 1)

    def test_distinct_updates(self):
        self.consume(
            f"/new {self.project} Develop"
        )
        self.consume(
            f"/new {self.project} Run tests",
            uid=2,
        )
        self.assertEqual(len(self.tasks()), 2)

    def test_same_objective_returns_existing_task(self):
        text = f"/new {self.project} Develop"

        self.consume(text)
        original = self.tasks()[0]

        self.consume(text, uid=2)

        self.assertEqual(len(self.tasks()), 1)
        self.assertEqual(self.tasks()[0], original)

        replies = self.store.read(
            "SELECT task_id,message FROM events "
            "WHERE kind='telegram_reply' ORDER BY id"
        )

        self.assertEqual(len(replies), 2)
        self.assertEqual(
            replies[1]["task_id"], original["id"]
        )
        self.assertIn(
            "đã tồn tại", replies[1]["message"]
        )
        self.assertEqual(
            self.store.setting("telegram_offset"), "3"
        )

    def test_same_objective_after_reopen(self):
        text = f"/new {self.project} Develop"

        self.consume(text)
        original = self.tasks()[0]

        self.bot.store = Store(self.tmp.name)
        self.consume(text, uid=2)

        self.assertEqual(len(self.tasks()), 1)
        self.assertEqual(self.tasks()[0], original)

    def test_same_objective_different_projects(self):
        other = self.store.project(
            "second fixture", "offline test"
        )

        self.consume(
            f"/new {self.project} Develop"
        )
        self.consume(
            f"/new {other} Develop", uid=2
        )

        self.assertEqual(len(self.tasks()), 2)

    def test_failed_task_not_automatically_retried(self):
        text = f"/new {self.project} Develop"

        self.consume(text)

        task = self.tasks()[0]["id"]

        with self.store.tx() as c:
            c.execute(
                "UPDATE tasks SET status='failed', "
                "attempts=allowance WHERE id=?",
                (task,),
            )

        original = self.tasks()[0]

        self.consume(text, uid=2)

        self.assertEqual(len(self.tasks()), 1)
        self.assertEqual(self.tasks()[0], original)

    def test_paused(self):
        with self.store.tx() as c:
            self.store.put(c, "paused", 1)
        self.consume(f"/new {self.project} Develop")
        self.assertEqual(self.tasks(), [])

    def test_secret_rejected(self):
        self.consume(
            f"/new {self.project} password=FIXTURE_VALUE"
        )
        self.assertEqual(self.tasks(), [])

        rows = self.store.read(
            "SELECT message FROM events"
        )
        self.assertFalse(any(
            "FIXTURE_VALUE" in r["message"]
            for r in rows
        ))

    def test_long_objective_rejected(self):
        self.consume(
            f"/new {self.project} " + "a" * 4097
        )
        self.assertEqual(self.tasks(), [])

    def test_unicode_byte_limit(self):
        self.assertFalse(valid_objective("界" * 2000))
        self.assertTrue(valid_objective("界" * 1000))

    def test_control_characters(self):
        self.assertFalse(valid_objective("abc\x00def"))
        self.assertFalse(valid_objective("abc\u202edef"))

    def test_unknown_command_not_task(self):
        self.select()
        self.consume("/unknown", uid=2)
        self.assertEqual(self.tasks(), [])

    def test_task_allowance(self):
        self.consume(f"/new {self.project} Develop")
        self.assertEqual(self.tasks()[0]["allowance"], 3)
        self.assertEqual(self.tasks()[0]["attempts"], 0)

    def test_acknowledgement(self):
        self.consume(f"/new {self.project} Develop")
        rows = self.store.read(
            "SELECT task_id,message FROM events "
            "WHERE kind='telegram_reply'"
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(
            rows[0]["task_id"], self.tasks()[0]["id"]
        )

    def test_no_api_ledger(self):
        self.consume(f"/new {self.project} Develop")
        self.assertEqual(
            self.store.read("SELECT * FROM api_requests"),
            [],
        )

    def test_atomic_rollback(self):
        text = f"/new {self.project} Develop"

        original = self.store.event

        def failing(c, task, kind, *args, **kwargs):
            if kind == "telegram_reply":
                raise RuntimeError("fixture_failure")
            return original(
                c, task, kind, *args, **kwargs
            )

        with patch.object(
            self.store, "event", side_effect=failing
        ):
            with self.assertRaises(RuntimeError):
                self.consume(text)

        self.assertEqual(self.tasks(), [])

        self.consume(text)
        self.assertEqual(len(self.tasks()), 1)

    def test_project_selection_persistent(self):
        self.select()
        self.bot.store = Store(self.tmp.name)
        self.consume("Develop software", uid=2)
        self.assertEqual(len(self.tasks()), 1)

    def test_command_falls_through(self):
        with self.store.tx() as c:
            self.assertFalse(
                handle_intake(
                    self.store, c, self.cfg, "/status"
                )
            )


if __name__ == "__main__":
    unittest.main()
