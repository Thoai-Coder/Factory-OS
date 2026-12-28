import tempfile
import unittest

from ai_factory.store import Store
from ai_factory.patch_history import (
    PatchHistory,
    patch_fingerprint,
)


class PatchHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.store = Store(self.tmp.name)
        self.project = self.store.project(
            "patch-history", "Offline history fixture"
        )

        self.task = self.store.submit(
            self.project,
            "Repair",
            "Repair source",
            "work",
            3
        )

        self.store.claim()

        self.digest = "a" * 64
        session = self.store.new_session(self.task)

        self.store.session_end(
            self.task,
            session,
            "verification_failed",
            self.digest,
            "verification_failed"
        )

        self.history = PatchHistory(self.store)

        self.fingerprint = patch_fingerprint(
            "src/value.py", "b" * 64, "c" * 64
        )

    def register(self):
        return self.history.register(
            self.task,
            self.digest,
            self.fingerprint
        )

    def test_first_patch_registered(self):
        self.assertTrue(self.register())
        self.assertEqual(self.history.count(self.task), 1)

    def test_duplicate_rejected(self):
        self.assertTrue(self.register())
        self.assertFalse(self.register())
        self.assertEqual(self.history.count(self.task), 1)

    def test_survives_store_restart(self):
        self.assertTrue(self.register())

        self.history = PatchHistory(Store(self.tmp.name))

        self.assertFalse(self.register())

    def test_checkpoint_mismatch(self):
        with self.assertRaises(ValueError):
            self.history.register(
                self.task, "d" * 64, self.fingerprint
            )

    def test_paused_system_denied(self):
        with self.store.tx() as conn:
            self.store.put(conn, "paused", 1)

        with self.assertRaises(ValueError):
            self.register()

    def test_stopped_task_denied(self):
        self.store.finish(
            self.task, "blocked", "offline_fixture"
        )

        with self.assertRaises(ValueError):
            self.register()

    def test_invalid_path_rejected(self):
        for path in (
            "../value.py",
            "tests/test_value.py",
            "src/../value.py",
            "/src/value.py",
        ):
            with self.subTest(path=path):
                with self.assertRaises(ValueError):
                    patch_fingerprint(
                        path, "b" * 64, "c" * 64
                    )

    def test_no_progress_rejected(self):
        with self.assertRaises(ValueError):
            patch_fingerprint(
                "src/value.py", "b" * 64, "b" * 64
            )

    def test_different_patch_distinct(self):
        self.assertTrue(self.register())

        other = patch_fingerprint(
            "src/value.py", "b" * 64, "d" * 64
        )

        self.assertTrue(self.history.register(
            self.task, self.digest, other
        ))

        self.assertEqual(self.history.count(self.task), 2)

    def test_history_never_changes_budget(self):
        before = self.store.task(self.task)
        ledger = self.store.read(
            "SELECT * FROM api_requests"
        )

        self.assertTrue(self.register())

        after = self.store.task(self.task)

        for key in (
            "attempts", "allowance", "rotations",
            "stale", "last_hash"
        ):
            self.assertEqual(before[key], after[key])

        self.assertEqual(
            ledger,
            self.store.read("SELECT * FROM api_requests")
        )


if __name__ == "__main__":
    unittest.main()
