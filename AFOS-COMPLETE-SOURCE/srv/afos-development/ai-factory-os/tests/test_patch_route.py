import sqlite3
import tempfile
import unittest

from contextlib import contextmanager
from pathlib import Path

from ai_factory.patch_route import (
    route_key,
    pin_route,
    route_pinned,
    block_reentry,
)


class RouteStore:

    def __init__(self, path):
        self.path = path

    @contextmanager
    def tx(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row

        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def value(self, conn, key):
        row = conn.execute(
            "SELECT value FROM settings WHERE key=?",
            (key,),
        ).fetchone()

        return row[0] if row else ""

    def setting(self, key):
        with self.tx() as conn:
            return self.value(conn, key)

    def put(self, conn, key, value):
        conn.execute(
            "INSERT OR REPLACE INTO settings VALUES(?,?)",
            (key, value),
        )

    def event(self, conn, task_id, kind, message):
        conn.execute(
            "INSERT INTO events VALUES(?,?,?)",
            (task_id, kind, message),
        )

    def finish(self, task_id, status, reason):
        with self.tx() as conn:
            conn.execute(
                "UPDATE tasks SET status=?,reason=? WHERE id=?",
                (status, reason, task_id),
            )


class PatchRouteTests(unittest.TestCase):

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)

        self.path = Path(directory.name) / "route.sqlite3"
        self.store = RouteStore(self.path)

        with self.store.tx() as conn:
            conn.execute(
                "CREATE TABLE settings "
                "(key TEXT PRIMARY KEY,value TEXT)"
            )

            conn.execute(
                "CREATE TABLE tasks "
                "(id INTEGER PRIMARY KEY,status TEXT,"
                "desired TEXT,reason TEXT)"
            )

            conn.execute(
                "CREATE TABLE events "
                "(task_id INTEGER,kind TEXT,message TEXT)"
            )

            conn.execute(
                "INSERT INTO tasks VALUES(1,'running','','')"
            )

            self.store.put(
                conn, "direct_patch_enabled", "1"
            )

            self.store.put(
                conn, "direct_patch_export:1", "1"
            )

    def set_value(self, key, value):
        with self.store.tx() as conn:
            self.store.put(conn, key, value)

    def test_pin_route(self):
        self.assertTrue(pin_route(self.store, 1))
        self.assertTrue(route_pinned(self.store, 1))

    def test_pin_survives_database_reopen(self):
        self.assertTrue(pin_route(self.store, 1))
        reopened = RouteStore(self.path)
        self.assertTrue(route_pinned(reopened, 1))

    def test_duplicate_pin_denied(self):
        self.assertTrue(pin_route(self.store, 1))
        self.assertFalse(pin_route(self.store, 1))

    def test_global_disable_denies_pin(self):
        self.set_value("direct_patch_enabled", "0")
        self.assertFalse(pin_route(self.store, 1))

    def test_export_revoked_denies_pin(self):
        self.set_value("direct_patch_export:1", "0")
        self.assertFalse(pin_route(self.store, 1))

    def test_pause_denies_pin(self):
        self.set_value("paused", "1")
        self.assertFalse(pin_route(self.store, 1))

    def test_operator_cancel_denies_pin(self):
        with self.store.tx() as conn:
            conn.execute(
                "UPDATE tasks SET desired='cancel' WHERE id=1"
            )

        self.assertFalse(pin_route(self.store, 1))

    def test_nonrunning_task_denied(self):
        with self.store.tx() as conn:
            conn.execute(
                "UPDATE tasks SET status='queued' WHERE id=1"
            )

        self.assertFalse(pin_route(self.store, 1))

    def test_missing_task_denied(self):
        self.assertFalse(pin_route(self.store, 99))

    def test_unpinned_task_preserves_old_route(self):
        self.assertFalse(block_reentry(self.store, 1))

    def test_pinned_task_blocks_reentry(self):
        self.assertTrue(pin_route(self.store, 1))

        reopened = RouteStore(self.path)

        self.assertTrue(block_reentry(reopened, 1))

        with reopened.tx() as conn:
            row = conn.execute(
                "SELECT status,reason FROM tasks WHERE id=1"
            ).fetchone()

        self.assertEqual(row["status"], "blocked")
        self.assertEqual(
            row["reason"],
            "direct_patch_recovery_required",
        )

    def test_revocation_does_not_unlock_route(self):
        self.assertTrue(pin_route(self.store, 1))
        self.set_value("direct_patch_export:1", "0")
        self.assertTrue(route_pinned(self.store, 1))

    def test_unknown_route_fails_closed(self):
        self.set_value(route_key(1), "unknown")
        self.assertTrue(block_reentry(self.store, 1))

    def test_invalid_task_id_denied(self):
        for value in (0, -1, True, "1", None):
            with self.assertRaises(ValueError):
                route_key(value)
