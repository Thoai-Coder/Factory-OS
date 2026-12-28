import ast
import inspect
import textwrap
import unittest

import test_batch_catalog as fixtures

from ai_factory.batch_startup import (
    recover_batch_startup,
)
from ai_factory.controller import (
    Controller,
    worker_lock,
)
from ai_factory.workspace import inventory


class BatchStartupTests(unittest.TestCase):

    def setUp(self):
        fixture = fixtures.BatchCatalogTests(
            methodName="test_catalog_roundtrip"
        )

        self.addCleanup(fixture.doCleanups)
        fixture.setUp()

        self.fixture = fixture
        self.f = fixture.f

    def startup(self):
        with worker_lock(self.f.store.root):
            return recover_batch_startup(
                self.f.store,
                self.f.manager,
            )

    def crash_at(self, point):
        self.fixture.crash_at(point)

    def test_empty_startup(self):
        self.assertEqual(
            self.startup(),
            [],
        )

    def test_startup_registered_only(self):
        self.fixture.register()
        self.fixture.reopen()

        result = self.startup()

        self.assertEqual(
            result[0]["status"],
            "original_preserved",
        )

        self.assertEqual(
            inventory(self.f.work),
            self.f.before,
        )

    def test_startup_prepared(self):
        self.crash_at("sqlite_prepared")

        self.startup()

        self.assertEqual(
            self.f.state(),
            "rolled_back",
        )

        self.assertEqual(
            inventory(self.f.work),
            self.f.before,
        )

    def test_startup_partial_write(self):
        self.crash_at("first_write")

        self.startup()

        self.assertEqual(
            inventory(self.f.work),
            self.f.before,
        )

        self.assertEqual(
            self.f.state(),
            "rolled_back",
        )

    def test_startup_committed(self):
        self.crash_at("sqlite_committed")

        result = self.startup()

        self.assertEqual(
            result[0]["status"],
            "committed_preserved",
        )

        self.assertEqual(
            inventory(self.f.work),
            self.f.after,
        )

    def test_startup_idempotent(self):
        self.crash_at("last_write")

        self.startup()

        self.assertEqual(
            self.startup(),
            [],
        )

    def test_startup_unknown_journal_denied(self):
        self.fixture.register()

        path = (
            self.f.store.root
            / "batch-promotion-journal"
            / ".promotion-unknown"
        )

        path.write_text("unknown")

        with self.assertRaises(ValueError):
            self.startup()

        self.assertTrue(path.exists())

        self.assertEqual(
            inventory(self.f.work),
            self.f.before,
        )

    def test_startup_unknown_source_denied(self):
        self.crash_at("first_write")

        (self.f.work / self.f.a).write_text(
            "a = 999\n"
        )

        current = inventory(self.f.work)

        with self.assertRaises(ValueError):
            self.startup()

        self.assertEqual(
            inventory(self.f.work),
            current,
        )

    def test_startup_preserves_api_ledger(self):
        self.crash_at("first_write")

        self.startup()

        self.assertEqual(
            self.f.ledger(),
            [],
        )

    def test_startup_does_not_complete_task(self):
        self.crash_at("sqlite_committed")

        self.startup()

        self.assertNotEqual(
            self.f.store.task(
                self.f.task
            )["status"],
            "succeeded",
        )

    def test_controller_recovery_order(self):
        source = textwrap.dedent(
            inspect.getsource(
                Controller.run
            )
        )

        tree = ast.parse(source)

        lock = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.With)
            and any(
                isinstance(
                    item.context_expr,
                    ast.Call,
                )
                and isinstance(
                    item.context_expr.func,
                    ast.Name,
                )
                and item.context_expr.func.id
                    == "worker_lock"
                for item in node.items
            )
        )

        calls = [
            ast.unparse(node.value)
            for node in lock.body
            if isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Call)
        ]

        batch = calls.index(
            "recover_batch_startup("
            "self.store, self.workspace)"
        )

        normal = calls.index(
            "self.store.recover()"
        )

        legacy = calls.index(
            "self._recover_promotions()"
        )

        self.assertLess(legacy, batch)
        self.assertLess(batch, normal)

    def test_controller_startup_single_call(self):
        source = textwrap.dedent(
            inspect.getsource(
                Controller.run
            )
        )

        calls = [
            node
            for node in ast.walk(
                ast.parse(source)
            )
            if isinstance(node, ast.Call)
            and isinstance(
                node.func,
                ast.Name,
            )
            and node.func.id
                == "recover_batch_startup"
        ]

        self.assertEqual(
            len(calls),
            1,
        )
