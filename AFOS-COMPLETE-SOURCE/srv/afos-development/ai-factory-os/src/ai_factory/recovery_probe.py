"""Strict validation of a bounded recovery probe response.

No network calls and no authority to clear the API gate.
"""

import json
import re
import secrets
from dataclasses import dataclass

MAX_RESPONSE_BYTES = 65536
MAX_OUTPUT_TOKENS = 128


@dataclass(frozen=True)
class ProbeChallenge:
    model: str
    nonce: str

    @classmethod
    def create(cls, model):
        if (
            not isinstance(model, str)
            or not re.fullmatch(
                r"[A-Za-z0-9._:/-]{1,128}", model
            )
        ):
            raise ValueError("invalid_model")

        return cls(
            model=model,
            nonce=secrets.token_hex(16),
        )

    def expected(self):
        return "AFOS_READY_" + self.nonce

    def body(self):
        return {
            "model": self.model,
            "input": (
                "Return exactly this text and nothing else: "
                + self.expected()
            ),
            "max_output_tokens": MAX_OUTPUT_TOKENS,
            "stream": False,
            "store": False,
        }


def unique_object(pairs):
    result = {}

    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_json_key")

        result[key] = value

    return result


def verify_response(challenge, status, raw):
    if not isinstance(challenge, ProbeChallenge):
        return False, "invalid_challenge"

    if type(status) is not int or status != 200:
        return False, "http_failure"

    if (
        not isinstance(raw, bytes)
        or not raw
        or len(raw) > MAX_RESPONSE_BYTES
    ):
        return False, "invalid_response_size"

    try:
        data = json.loads(
            raw,
            object_pairs_hook=unique_object,
        )
    except (
        ValueError, TypeError,
        UnicodeError, RecursionError,
    ):
        return False, "invalid_response"

    if not isinstance(data, dict):
        return False, "invalid_response"

    if data.get("status") != "completed":
        return False, "response_not_completed"

    if data.get("error") is not None:
        return False, "provider_error"

    if data.get("incomplete_details") is not None:
        return False, "response_incomplete"

    if data.get("model") != challenge.model:
        return False, "model_mismatch"

    output = data.get("output")

    if not isinstance(output, list):
        return False, "invalid_output"

    texts = []

    for item in output:
        if not isinstance(item, dict):
            return False, "invalid_output"

        if item.get("type") == "reasoning":
            continue

        if (
            item.get("type") != "message"
            or item.get("role") != "assistant"
            or item.get("status") != "completed"
        ):
            return False, "unexpected_output"

        content = item.get("content")

        if not isinstance(content, list):
            return False, "invalid_content"

        for part in content:
            if (
                not isinstance(part, dict)
                or part.get("type") != "output_text"
                or not isinstance(part.get("text"), str)
            ):
                return False, "unexpected_content"

            texts.append(part["text"])

    if texts != [challenge.expected()]:
        return False, "challenge_mismatch"

    return True, "model_response_verified"
