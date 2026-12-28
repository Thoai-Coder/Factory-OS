"""Bounded HTTPS transport for trusted recovery orchestration.

The caller must reserve an authorized request before sending.
This module does not authorize requests or clear API gates.
"""

import http.client
import json
import re
import ssl
from urllib.parse import urlsplit

from .recovery_probe import (
    MAX_RESPONSE_BYTES,
    MAX_OUTPUT_TOKENS,
)


MAX_REQUEST_BYTES = 4096
ALLOWED_HOSTS = frozenset({
    "api.nghimmo.com",
    "api.orimise.com",
})


class RecoveryTransportError(RuntimeError):
    pass


class RecoveryTransport:
    def __init__(
        self,
        base_url,
        model,
        credential_reader,
        connection_factory=None,
    ):
        url = urlsplit(base_url)

        if (
            url.scheme != "https"
            or url.hostname not in ALLOWED_HOSTS
            or url.username is not None
            or url.password is not None
            or url.port not in (None, 443)
            or url.path.rstrip("/") != "/v1"
            or url.query
            or url.fragment
        ):
            raise ValueError("invalid_recovery_endpoint")

        if (
            not isinstance(model, str)
            or not re.fullmatch(
                r"[A-Za-z0-9._:/-]{1,128}", model
            )
        ):
            raise ValueError("invalid_model")

        if not callable(credential_reader):
            raise ValueError("invalid_credential_reader")

        self.host = url.hostname
        self.model = model
        self.credential_reader = credential_reader
        self.connection_factory = (
            connection_factory
            or http.client.HTTPSConnection
        )

    def validate(self, wire):
        if (
            not isinstance(wire, bytes)
            or not 1 <= len(wire) <= MAX_REQUEST_BYTES
        ):
            raise ValueError("invalid_request_size")

        body = json.loads(wire)

        if not isinstance(body, dict):
            raise ValueError("invalid_request")

        if set(body) != {
            "model",
            "input",
            "max_output_tokens",
            "stream",
            "store",
        }:
            raise ValueError("invalid_request_fields")

        if (
            body["model"] != self.model
            or body["stream"] is not False
            or body["store"] is not False
            or type(body["max_output_tokens"]) is not int
            or not 1 <= body["max_output_tokens"]
                <= MAX_OUTPUT_TOKENS
        ):
            raise ValueError("invalid_request_policy")

        if (
            not isinstance(body["input"], str)
            or not re.fullmatch(
                r"Return exactly this text and nothing else: "
                r"AFOS_READY_[a-f0-9]{32}",
                body["input"],
            )
        ):
            raise ValueError("invalid_probe_challenge")

    def __call__(self, wire):
        self.validate(wire)

        conn = None

        try:
            key = self.credential_reader()

            if (
                not isinstance(key, str)
                or not 1 <= len(key) <= 8192
                or not re.fullmatch(
                    r"[!-~]+", key
                )
            ):
                raise RecoveryTransportError(
                    "credential_invalid"
                )

            conn = self.connection_factory(
                self.host,
                port=443,
                timeout=15,
                context=ssl.create_default_context(),
            )

            conn.request(
                "POST",
                "/v1/responses",
                body=wire,
                headers={
                    "Authorization": "Bearer " + key,
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "Accept-Encoding": "identity",
                    "Connection": "close",
                },
            )

            response = conn.getresponse()

            encoding = response.getheader(
                "Content-Encoding", "identity"
            )

            if encoding.lower() != "identity":
                raise RecoveryTransportError(
                    "unsupported_encoding"
                )

            raw = response.read(
                MAX_RESPONSE_BYTES + 1
            )

            if len(raw) > MAX_RESPONSE_BYTES:
                raise RecoveryTransportError(
                    "response_too_large"
                )

            return response.status, raw

        except RecoveryTransportError:
            raise

        except Exception:
            raise RecoveryTransportError(
                "transport_unavailable"
            ) from None

        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
