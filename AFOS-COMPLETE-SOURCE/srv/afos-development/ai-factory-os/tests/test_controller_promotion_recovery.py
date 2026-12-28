import tempfile
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ai_factory.config import Config
from ai_factory.controller import Controller
from ai_factory.store import Store
from ai_factory.workspace import Workspace, inventory
from ai_factory.promotion_journal import PromotionJournal
from ai_factory.patch_promotion import digest_inventory


class ControllerPromotionRecoveryTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.store = Store(self.tmp.name)
        self.manager = Workspace(self.store.root)

        self.project = self.store.project(
            "Recovery fixture",
            "Recover interrupted promotion"
        )

        self.workspace = self.manager.path(self.project)

        (self.workspace / "src").mkdir()

        self.source = self.workspace / "src/value.py"
        self.source.write_text("value = 1\n")

        self.original = inventory(self.workspace)
        self.before = self.manager.checkpoint(self.project)

        self.source.write_text("value = 2\n")
        self.proposed = inventory(self.workspace)
        self.source.write_text("value = 1\n")

        self.directory = (
            Path(self.store.root) / "promotion-journal"
        )

        self.controller = Controller(
            Config(),
            self.store,
            SimpleNamespace(),
            SimpleNamespace(),
        )

    def prepare(self):
        journal = PromotionJournal(
            self.manager,
            self.directory,
        )

        journal.prepare(
            self.project,
            path="src/value.py",
            before=self.before,
            after=digest_inventory(self.proposed),
            old_sha256=self.original["src/value.py"],
            new_sha256=self.proposed["src/value.py"],
            mode=0o600,
        )

        return journal

    def test_no_journal(self):
        self.assertEqual(
            self.controller._recover_promotions(), {}
        )
        self.assertFalse(self.directory.exists())

    def test_unfinished_promotion_rollback(self):
        self.prepare()
        self.source.write_text("value = 2\n")

        result = self.controller._recover_promotions()

        self.assertEqual(
            result[self.project], "rolled_back"
        )

        self.assertEqual(
            inventory(self.workspace), self.original
        )

    def test_committed_promotion_preserved(self):
        journal = self.prepare()
        self.source.write_text("value = 2\n")
        journal.commit(self.project)

        result = self.controller._recover_promotions()

        self.assertEqual(
            result[self.project], "committed_preserved"
        )

        self.assertEqual(
            inventory(self.workspace), self.proposed
        )

    def test_external_mutation_denied(self):
        self.prepare()
        self.source.write_text("value = 99\n")

        with self.assertRaises(ValueError):
            self.controller._recover_promotions()

        self.assertEqual(
            self.source.read_text(), "value = 99\n"
        )

    def test_recovery_is_idempotent(self):
        self.prepare()
        self.source.write_text("value = 2\n")

        self.controller._recover_promotions()

        self.assertEqual(
            self.controller._recover_promotions(), {}
        )

    def test_no_api_ledger_changes(self):
        self.prepare()
        self.source.write_text("value = 2\n")

        before = self.store.read(
            "SELECT * FROM api_requests"
        )

        self.controller._recover_promotions()

        self.assertEqual(
            before,
            self.store.read("SELECT * FROM api_requests")
        )

    def test_startup_fails_closed(self):
        with patch.object(
            self.controller,
            "_recover_promotions",
            side_effect=ValueError("journal_invalid"),
        ), patch.object(
            self.store, "recover"
        ) as recover:
            with self.assertRaises(ValueError):
                self.controller.run(once=True)

            recover.assert_not_called()


if __name__ == "__main__":
    unittest.main()
