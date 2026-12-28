import tempfile
import unittest

from pathlib import Path

from ai_factory.store import Store
from ai_factory.patch_route import (
    pin_batch_route,
    pin_route,
    route_key,
    route_pinned,
    block_reentry,
)


class BatchRouteTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.root = str(
            Path(temp.name) / "state"
        )

        self.store = Store(self.root)

        self.project = self.store.project(
            "Batch route",
            "Verify durable route ownership",
        )

        self.task = self.store.submit(
            self.project,
            "Repair",
            "Repair authorized source",
            "work",
            3,
        )

        self.store.claim()

        self.checkpoint = "a" * 64

        with self.store.tx() as conn:
            conn.execute(
                "UPDATE tasks SET last_hash=? "
                "WHERE id=?",
                (self.checkpoint, self.task),
            )

        self.setting("batch_patch_enabled", "1")
        self.setting(
            "batch_patch_export:" + str(self.task),
            "1",
        )

    def setting(self, key, value):
        with self.store.tx() as conn:
            self.store.put(conn, key, value)

    def pin(self):
        return pin_batch_route(
            self.store,
            self.task,
            self.checkpoint,
        )

    def enable_direct(self):
        self.setting("direct_patch_enabled", "1")
        self.setting(
            "direct_patch_export:" + str(self.task),
            "1",
        )

    def test_batch_pin(self):
        self.assertTrue(self.pin())

        self.assertEqual(
            self.store.setting(route_key(self.task)),
            "batch_patch",
        )

    def test_duplicate_pin_denied(self):
        self.assertTrue(self.pin())
        self.assertFalse(self.pin())

    def test_direct_cannot_replace_batch(self):
        self.enable_direct()
        self.assertTrue(self.pin())

        self.assertFalse(
            pin_route(self.store, self.task)
        )

    def test_batch_cannot_replace_direct(self):
        self.enable_direct()

        self.assertTrue(
            pin_route(self.store, self.task)
        )

        self.assertFalse(self.pin())

    def test_restart_preserves_route(self):
        self.assertTrue(self.pin())

        reopened = Store(self.root)

        self.assertTrue(
            route_pinned(reopened, self.task)
        )

        self.assertFalse(
            pin_batch_route(
                reopened,
                self.task,
                self.checkpoint,
            )
        )

    def test_reentry_blocked(self):
        self.assertTrue(self.pin())

        self.assertTrue(
            block_reentry(
                self.store, self.task
            )
        )

        self.assertEqual(
            self.store.task(self.task)["status"],
            "blocked",
        )

    def test_global_permission_denied(self):
        self.setting("batch_patch_enabled", "0")
        self.assertFalse(self.pin())

    def test_export_permission_denied(self):
        self.setting(
            "batch_patch_export:" + str(self.task),
            "0",
        )

        self.assertFalse(self.pin())

    def test_checkpoint_mismatch(self):
        self.assertFalse(
            pin_batch_route(
                self.store,
                self.task,
                "b" * 64,
            )
        )

    def test_invalid_checkpoint(self):
        with self.assertRaises(ValueError):
            pin_batch_route(
                self.store,
                self.task,
                "invalid",
            )

    def test_global_pause(self):
        self.setting("paused", "1")
        self.assertFalse(self.pin())

    def test_operator_cancel(self):
        with self.store.tx() as conn:
            conn.execute(
                "UPDATE tasks SET desired='cancel' "
                "WHERE id=?",
                (self.task,),
            )

        self.assertFalse(self.pin())

    def test_verify_recovery_denied(self):
        self.setting(
            "verify_recovery:" + str(self.task),
            "1",
        )

        self.assertFalse(self.pin())

    def test_unknown_route_denied(self):
        self.setting(
            route_key(self.task),
            "unknown_route",
        )

        self.assertFalse(self.pin())

    def test_no_api_request(self):
        self.assertTrue(self.pin())

        rows = self.store.read(
            "SELECT COUNT(*) AS total "
            "FROM api_requests"
        )

        self.assertEqual(rows[0]["total"], 0)
