import tempfile
import unittest

from concurrent.futures import ThreadPoolExecutor

from ai_factory.config import Config
from ai_factory.store import Store
from ai_factory.patch_provider import budget_available


class PatchBudgetTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.now = 1000000
        self.store = Store(
            self.tmp.name,
            lambda: self.now,
        )

        self.cfg = Config(
            max_requests_per_day=100,
            max_requests_per_task=50,
            max_requests_per_session=20,
        )

        self.project = self.store.project(
            "Patch budget",
            "Offline fixture",
        )

        self.task = self.store.submit(
            self.project,
            "Repair",
            "Repair source",
            "work",
            5,
        )

        self.store.claim()
        self.session = self.store.new_session(self.task)

    def reserve(self, purpose="direct_patch"):
        return self.store.reserve(
            self.cfg,
            self.task,
            self.session,
            purpose,
            100,
        )

    def rotate(self):
        self.store.session_end(
            self.task,
            self.session,
            "context_rotate",
            "a" * 64,
            "",
        )

        self.session = self.store.new_session(self.task)

    def count(self):
        return self.store.read(
            "SELECT count(*) AS total FROM api_requests "
            "WHERE task_id=? AND purpose='direct_patch'",
            (self.task,),
        )[0]["total"]

    def test_four_requests_allowed(self):
        for _ in range(4):
            self.reserve()

        self.assertEqual(self.count(), 4)

    def test_fifth_request_denied(self):
        for _ in range(4):
            self.reserve()

        with self.assertRaisesRegex(
            ValueError, "patch_request_limit"
        ):
            self.reserve()

        self.assertEqual(self.count(), 4)

    def test_failed_requests_count(self):
        for _ in range(4):
            request = self.reserve()
            self.store.complete_request(
                request, "upstream"
            )

        with self.assertRaisesRegex(
            ValueError, "patch_request_limit"
        ):
            self.reserve()

    def test_ambiguous_requests_count(self):
        for _ in range(4):
            request = self.reserve()
            self.store.complete_request(
                request, "ambiguous"
            )

        with self.assertRaisesRegex(
            ValueError, "patch_request_limit"
        ):
            self.reserve()

    def test_context_rotation_preserves_limit(self):
        for _ in range(2):
            self.reserve()

        self.rotate()

        for _ in range(2):
            self.reserve()

        with self.assertRaisesRegex(
            ValueError, "patch_request_limit"
        ):
            self.reserve()

    def test_database_reopen_preserves_limit(self):
        for _ in range(4):
            self.reserve()

        self.store = Store(
            self.tmp.name,
            lambda: self.now,
        )

        with self.assertRaisesRegex(
            ValueError, "patch_request_limit"
        ):
            self.reserve()

    def test_new_day_does_not_reset_patch_limit(self):
        for _ in range(4):
            self.reserve()

        self.now += 86400

        with self.assertRaisesRegex(
            ValueError, "patch_request_limit"
        ):
            self.reserve()

    def test_atomic_concurrent_admission(self):
        def attempt(_):
            try:
                self.reserve()
                return True
            except ValueError as exc:
                if str(exc) != "patch_request_limit":
                    raise
                return False

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(attempt, range(12)))

        self.assertEqual(sum(results), 4)
        self.assertEqual(self.count(), 4)

    def test_missing_session_denied(self):
        with self.assertRaisesRegex(
            ValueError, "patch_session_required"
        ):
            self.store.reserve(
                self.cfg,
                self.task,
                None,
                "direct_patch",
                100,
            )

        self.assertEqual(self.count(), 0)

    def test_session_limit_includes_other_requests(self):
        self.cfg = Config(
            max_requests_per_day=100,
            max_requests_per_task=50,
            max_requests_per_session=2,
        )

        self.reserve("controller")
        self.reserve("controller")

        with self.assertRaisesRegex(
            ValueError, "session_request_limit"
        ):
            self.reserve()

        self.assertEqual(self.count(), 0)

    def test_existing_task_limit_preserved(self):
        self.cfg = Config(
            max_requests_per_day=100,
            max_requests_per_task=2,
            max_requests_per_session=20,
        )

        self.reserve("controller")
        self.reserve()

        with self.assertRaisesRegex(
            ValueError, "task_request_limit"
        ):
            self.reserve()

        self.assertEqual(self.count(), 1)

    def test_preflight_matches_atomic_limit(self):
        self.assertTrue(budget_available(
            self.store,
            self.cfg,
            self.task,
            self.session,
        ))

        for _ in range(4):
            self.reserve()

        self.assertFalse(budget_available(
            self.store,
            self.cfg,
            self.task,
            self.session,
        ))
