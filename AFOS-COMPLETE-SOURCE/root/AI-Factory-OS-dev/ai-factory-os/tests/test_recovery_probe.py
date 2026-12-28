import json
import tempfile
import unittest
from pathlib import Path

from ai_factory.store import Store
from ai_factory.api_recovery_schedule import RecoverySchedule
from ai_factory.recovery_reservation import RecoveryReservation
from ai_factory.recovery_probe import (
    ProbeChallenge,
    verify_response,
    MAX_RESPONSE_BYTES,
)


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.challenge = ProbeChallenge.create(
            "gpt-6.3-astra"
        )

        self.data = {
            "status": "completed",
            "model": self.challenge.model,
            "error": None,
            "incomplete_details": None,
            "output": [{
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{
                    "type": "output_text",
                    "text": self.challenge.expected(),
                }],
            }],
        }

    def verify(self, status=200):
        return verify_response(
            self.challenge,
            status,
            json.dumps(self.data).encode(),
        )[0]

    def test_valid_response(self):
        self.assertTrue(self.verify())

    def test_unique_challenges(self):
        second = ProbeChallenge.create(
            self.challenge.model
        )
        self.assertNotEqual(
            self.challenge.nonce,
            second.nonce,
        )

    def test_wrong_model(self):
        self.data["model"] = "other-model"
        self.assertFalse(self.verify())

    def test_http_error(self):
        self.assertFalse(self.verify(429))

    def test_incomplete(self):
        self.data["status"] = "incomplete"
        self.assertFalse(self.verify())

    def test_missing_status(self):
        del self.data["status"]
        self.assertFalse(self.verify())

    def test_provider_error(self):
        self.data["error"] = {
            "code": "insufficient_quota"
        }
        self.assertFalse(self.verify())

    def test_incomplete_details(self):
        self.data["incomplete_details"] = {
            "reason": "max_output_tokens"
        }
        self.assertFalse(self.verify())

    def test_wrong_challenge(self):
        self.data["output"][0]["content"][0][
            "text"
        ] = "READY"
        self.assertFalse(self.verify())

    def test_old_challenge(self):
        second = ProbeChallenge.create(
            self.challenge.model
        )

        self.assertFalse(
            verify_response(
                second,
                200,
                json.dumps(self.data).encode(),
            )[0]
        )

    def test_models_listing_not_ready(self):
        self.data = {
            "data": [{"id": self.challenge.model}]
        }
        self.assertFalse(self.verify())

    def test_empty_output(self):
        self.data["output"] = []
        self.assertFalse(self.verify())

    def test_tool_call_denied(self):
        self.data["output"].append({
            "type": "function_call"
        })
        self.assertFalse(self.verify())

    def test_reasoning_allowed(self):
        self.data["output"].insert(
            0, {"type": "reasoning"}
        )
        self.assertTrue(self.verify())

    def test_refusal_denied(self):
        self.data["output"][0]["content"][0][
            "type"
        ] = "refusal"
        self.assertFalse(self.verify())

    def test_wrong_role(self):
        self.data["output"][0]["role"] = "user"
        self.assertFalse(self.verify())

    def test_duplicate_json_keys(self):
        self.assertFalse(
            verify_response(
                self.challenge,
                200,
                b'{"status":"failed","status":"completed"}',
            )[0]
        )

    def test_oversized_response(self):
        self.assertFalse(
            verify_response(
                self.challenge,
                200,
                b"x" * (MAX_RESPONSE_BYTES+1),
            )[0]
        )

    def test_invalid_json(self):
        self.assertFalse(
            verify_response(
                self.challenge, 200, b"{"
            )[0]
        )

    def test_bounded_request(self):
        body = self.challenge.body()

        self.assertFalse(body["store"])
        self.assertFalse(body["stream"])
        self.assertNotIn("tools", body)
        self.assertLessEqual(
            len(json.dumps(body).encode()), 4096
        )

    def test_invalid_model(self):
        with self.assertRaises(ValueError):
            ProbeChallenge.create("invalid model")


class GenerationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.now = 1800000000
        self.store = Store(
            Path(self.tmp.name),
            clock=lambda: self.now,
        )

        self.block()

        self.schedule = RecoverySchedule(self.store)
        self.ticket = self.schedule.claim(
            enabled=True, manual=True
        )

    def block(self):
        with self.store.tx() as c:
            self.store.put(c, "api_reason", "quota")
            self.store.put(c, "api_until", self.now+86400)

    def test_new_same_reason_denies_reservation(self):
        self.block()

        with self.assertRaisesRegex(
            ValueError, "block_changed"
        ):
            RecoveryReservation(self.store).reserve(
                self.ticket,
                daily_limit=120,
                probe_limit=3,
                authorized=True,
                emergency_stop=False,
                security_blocked=False,
                request_bytes=128,
            )

    def test_new_same_reason_denies_completion(self):
        self.block()

        self.assertFalse(
            self.schedule.complete(
                self.ticket, "ready"
            )
        )

    def test_new_incident_creates_new_schedule(self):
        self.block()

        second = self.schedule.claim(
            enabled=True, manual=True
        )

        self.assertNotEqual(
            self.ticket["generation"],
            second["generation"],
        )

        self.assertNotEqual(
            self.ticket["block_generation"],
            second["block_generation"],
        )
