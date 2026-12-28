import unittest
from unittest.mock import patch

import test_batch_dispatch as baseline
from ai_factory.provider import ProviderError


class BatchIntegrationGuards(unittest.TestCase):

    def setUp(self):
        self.fixture = baseline.BatchDispatchTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()

    def test_known_values_forwarded(self):
        f = self.fixture
        f.controller.runner.provider.key = "fixture-value-a"
        f.controller.runner.provider.api_key = "fixture-value-b"

        self.assertTrue(f.dispatch())

        args = f.worker.run.call_args.kwargs
        self.assertEqual(
            args["known_secrets"],
            ("fixture-value-a", "fixture-value-b"),
        )

    def test_provider_failure_no_fallback(self):
        f = self.fixture
        f.worker.run.side_effect = ProviderError("timeout")

        with patch(
            "ai_factory.batch_dispatch.apply_provider_failure"
        ) as backoff:
            self.assertTrue(f.dispatch())
            backoff.assert_called_once()

        f.worker.run.assert_called_once()
        f.store.session_end.assert_called_once()
        f.store.finish.assert_called_once()
        self.assertEqual(
            f.store.finish.call_args.args[1], "blocked"
        )

    def test_stop_callback(self):
        f = self.fixture

        def stop(**kwargs):
            f.controller.stopping = True
            self.assertTrue(kwargs["stopping"]())
            raise ValueError("operator_stop")

        f.worker.run.side_effect = stop
        self.assertTrue(f.dispatch())
        f.store.finish.assert_called_once_with(
            1, "paused", "operator_stop"
        )

    def test_stop_during_verification(self):
        f = self.fixture

        def stop(**kwargs):
            f.controller.stopping = True
            return {
                "status": "rejected",
                "fallback_allowed": False,
            }

        f.worker.run.side_effect = stop
        self.assertTrue(f.dispatch())
        f.store.finish.assert_called_once_with(
            1, "paused", "operator_stop"
        )
