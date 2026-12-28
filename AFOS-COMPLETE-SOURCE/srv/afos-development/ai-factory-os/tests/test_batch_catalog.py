import copy
import unittest

from unittest.mock import patch

import test_batch_sigkill as fixtures

from ai_factory.batch_catalog import BatchCatalog
from ai_factory.controller import worker_lock
from ai_factory.workspace import inventory


class BatchCatalogTests(unittest.TestCase):

    def setUp(self):
        fixture = fixtures.BatchSigkillTests(
            methodName="test_recovery_is_idempotent"
        )

        self.addCleanup(fixture.doCleanups)
        fixture.setUp()

        self.fixture = fixture
        self.f = fixture.f
        self.catalog = BatchCatalog(
            self.f.bridge
        )

    def register(self):
        with worker_lock(self.f.store.root):
            return self.catalog.register(
                self.f.record,
                scope=self.f.scope,
            )

    def reopen(self):
        self.fixture.reopen()

        self.catalog = BatchCatalog(
            self.f.bridge
        )

    def recover(self):
        with worker_lock(self.f.store.root):
            return self.catalog.recover_all()

    def crash_at(self, point):
        self.register()
        self.fixture.crash_at(point)
        self.reopen()

    def assert_original(self):
        self.assertEqual(
            inventory(self.f.work),
            self.f.before,
        )

        self.assertEqual(
            self.f.ledger(),
            [],
        )

    def test_catalog_roundtrip(self):
        self.register()
        self.reopen()

        record, scope, state = self.catalog.load(
            self.f.session
        )

        self.assertEqual(
            record,
            self.f.record,
        )

        self.assertEqual(
            scope,
            self.f.scope,
        )

        self.assertEqual(
            state,
            "pending",
        )

    def test_duplicate_registration(self):
        self.register()

        with self.assertRaises(ValueError):
            self.register()

    def test_recover_without_commit(self):
        self.register()
        self.reopen()

        result = self.recover()

        self.assertEqual(
            result[0]["status"],
            "original_preserved",
        )

        self.assert_original()
        self.assertEqual(self.recover(), [])

    def test_recover_prepared_without_journal(self):
        self.crash_at("sqlite_prepared")

        self.recover()
        self.assert_original()

        self.assertEqual(
            self.f.state(),
            "rolled_back",
        )

    def test_recover_journal_prepared(self):
        self.crash_at("journal_prepared")

        self.recover()
        self.assert_original()

    def test_recover_partial_write(self):
        self.crash_at("first_write")

        self.recover()
        self.assert_original()

    def test_recover_full_write(self):
        self.crash_at("last_write")

        self.recover()
        self.assert_original()

    def test_recover_committed(self):
        self.crash_at("sqlite_committed")

        result = self.recover()

        self.assertEqual(
            result[0]["status"],
            "committed_preserved",
        )

        self.assertEqual(
            inventory(self.f.work),
            self.f.after,
        )

        self.assertEqual(self.recover(), [])

    def test_recover_after_journal_clear(self):
        self.crash_at("journal_cleared")

        self.recover()

        self.assertEqual(
            inventory(self.f.work),
            self.f.after,
        )

    def test_catalog_tampering_denied(self):
        self.register()

        with self.f.store.tx() as conn:
            conn.execute(
                "UPDATE batch_catalog "
                "SET record_digest=?",
                ("f" * 64,),
            )

        with self.assertRaises(ValueError):
            self.recover()

        self.assert_original()

    def test_unknown_journal_entry_preserved(self):
        self.register()

        path = (
            self.f.store.root
            / "batch-promotion-journal"
            / ".promotion-unknown"
        )

        path.write_text("unknown")

        with self.assertRaises(ValueError):
            self.recover()

        self.assertTrue(path.exists())
        self.assert_original()

    def test_uncatalogued_commit_denied(self):
        self.fixture.crash_at(
            "sqlite_prepared"
        )

        self.reopen()

        with self.assertRaises(ValueError):
            self.recover()

        self.assert_original()

    def test_catalogued_promotion(self):
        with worker_lock(self.f.store.root):
            result = self.catalog.promote(
                self.f.record,
                self.f.candidate,
                scope=self.f.scope,
                may_continue=lambda: (
                    self.f.store.may_continue(
                        self.f.task
                    )
                ),
            )

        self.assertEqual(
            result["status"],
            "committed",
        )

        self.assertEqual(
            inventory(self.f.work),
            self.f.after,
        )

        self.assertEqual(
            self.catalog.load(
                self.f.session
            )[2],
            "resolved",
        )

        self.assertEqual(self.f.ledger(), [])

    def test_unbound_workspace_change_denied(self):
        self.register()

        (self.f.work / self.f.a).write_text(
            "a = 999\n"
        )

        current = inventory(self.f.work)

        with self.assertRaises(ValueError):
            self.recover()

        self.assertEqual(
            inventory(self.f.work),
            current,
        )
