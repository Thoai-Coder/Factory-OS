import tempfile
import threading
import time
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ai_factory.gateway import serve


class GatewayQueueTests(unittest.TestCase):

    def test_waiting_request_acquires_after_release(self):
        with tempfile.TemporaryDirectory() as root:
            with serve(
                Path(root), SimpleNamespace(), 1, "test"
            ) as (_, gateway):

                gateway.guard.acquire()
                result = []

                def waiting():
                    outcome = gateway.acquire_request(
                        lambda: True
                    )
                    result.append(outcome)

                    if outcome == "acquired":
                        gateway.guard.release()

                thread = threading.Thread(target=waiting)
                thread.start()

                try:
                    deadline = time.monotonic() + 2

                    while time.monotonic() < deadline:
                        if gateway.diagnostic_snapshot()[
                            "queued_requests"
                        ] == 1:
                            break
                        time.sleep(0.01)

                    self.assertEqual(
                        gateway.diagnostic_snapshot()[
                            "queued_requests"
                        ], 1
                    )

                finally:
                    gateway.guard.release()
                    thread.join(timeout=3)

                self.assertEqual(result, ["acquired"])

    def test_queue_timeout_is_bounded(self):
        with tempfile.TemporaryDirectory() as root:
            with serve(
                Path(root), SimpleNamespace(), 1, "test"
            ) as (_, gateway):

                gateway.guard.acquire()

                try:
                    with patch(
                        "ai_factory.gateway.QUEUE_WAIT_SECONDS",
                        0.05
                    ):
                        outcome = gateway.acquire_request(
                            lambda: True
                        )

                    self.assertEqual(outcome, "timeout")

                    self.assertEqual(
                        gateway.diagnostic_snapshot()[
                            "queue_timeouts"
                        ], 1
                    )

                finally:
                    gateway.guard.release()

    def test_disconnected_client_is_not_admitted(self):
        with tempfile.TemporaryDirectory() as root:
            with serve(
                Path(root), SimpleNamespace(), 1, "test"
            ) as (_, gateway):

                outcome = gateway.acquire_request(
                    lambda: False
                )

                self.assertEqual(outcome, "cancelled")
                self.assertFalse(gateway.guard.locked())
