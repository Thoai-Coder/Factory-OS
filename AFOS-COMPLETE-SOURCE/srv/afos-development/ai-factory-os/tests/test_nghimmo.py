"""Offline contract tests for the Nghimmo Responses adapter.

These tests never contact Nghimmo and never read the staging credential.
"""
import json
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from ai_factory.config import Config
from ai_factory.provider import Orimise, ProviderError, error_category


class Ledger:
    def __init__(self):
        self.completed = []
        self.next_id = 1

    def reserve(self, cfg, task, session, purpose, request_bytes):
        return self.next_id

    def may_continue(self, task):
        return True

    def complete_request(self, request, status, usage):
        self.completed.append((request, status, usage))


class Response:
    def __init__(self, chunks=(), status=200, content_type="application/json", raw=b""):
        self.status = status
        self._chunks = iter(chunks if chunks else ([raw] if raw else []))
        self._content_type = content_type
        self._raw = raw

    def getheader(self, name, default=None):
        if name == "Content-Type":
            return self._content_type
        return default

    def read(self, size):
        value = self._raw[:size]
        self._raw = self._raw[size:]
        return value

    def read1(self, size):
        return next(self._chunks, b"")


class Connection:
    response = None
    requests = []

    def __init__(self, *args, **kwargs):
        self.__class__.requests = []

    def request(self, method, path, body=None, headers=None):
        self.__class__.requests.append((method, path, body, headers))

    def getresponse(self):
        return self.__class__.response

    def close(self):
        return None


class NghimmoTests(unittest.TestCase):
    def setUp(self):
        self.cfg = Config(
            mode="nghimmo", engine="codex", base_url="https://api.nghimmo.com/v1",
            model="gpt-6.3-astra", key_file="/credential/not-read-in-mock-tests",
        )
        self.store = Ledger()
        self.provider = Orimise.__new__(Orimise)
        self.provider.cfg = self.cfg
        self.provider.store = self.store
        self.provider.key = "mock-bearer-token"
        import tempfile as _credential_tempfile
        from pathlib import Path as _CredentialPath
        from dataclasses import replace as _credential_replace
        _credential_dir = _credential_tempfile.TemporaryDirectory()
        self.addCleanup(_credential_dir.cleanup)
        _credential_path = _CredentialPath(_credential_dir.name) / "fixture.key"
        _credential_path.write_text(self.provider.key, encoding='utf-8')
        _credential_path.chmod(0o600)
        self.provider.cfg = _credential_replace(
            self.provider.cfg, key_file=str(_credential_path)
        )

    def send(self, response, body):
        Connection.response = response
        with patch("ai_factory.provider.http.client.HTTPSConnection", Connection):
            return self.provider.send(body)

    def test_config_requires_exact_nghimmo_endpoint_and_model(self):
        valid = dict(mode="nghimmo", engine="codex", key_file="credential",
                     base_url="https://api.nghimmo.com/v1", model="gpt-6.3-astra")
        self.assertEqual(Config(**valid).base_url, "https://api.nghimmo.com/v1")
        for field, value in (("base_url", "https://example.test/v1"),
                             ("base_url", "http://api.nghimmo.com/v1"),
                             ("model", "gpt-6.1-sol"),
                             ("key_file", "")):
            with self.subTest(field=field, value=value):
                candidate = dict(valid, **{field: value})
                with self.assertRaises(ValueError):
                    Config(**candidate)

    def test_json_request_uses_responses_path_model_bearer_and_no_store(self):
        result = {"id": "resp_1", "status": "completed", "usage": {"input_tokens": 4},
                  "output": []}
        body = {"model": "gpt-6.3-astra", "input": "hello", "store": True}
        returned = self.send(Response(raw=json.dumps(result).encode()), body)
        self.assertEqual(returned, result)
        method, path, wire, headers = Connection.requests[0]
        self.assertEqual((method, path), ("POST", "/v1/responses"))
        sent = json.loads(wire)
        self.assertEqual(sent["model"], "gpt-6.3-astra")
        self.assertFalse(sent["store"])
        self.assertEqual(headers["Authorization"], "Bearer mock-bearer-token")
        self.assertEqual(self.store.completed, [(1, "ok", {"input_tokens": 4})])

    def test_sse_stream_requires_completion_and_persists_usage(self):
        def event(value):
            return b"data: " + json.dumps(value).encode() + b"\n\n"

        body = {"model": "gpt-6.3-astra", "input": "hello", "stream": True}
        response = Response([
            event({"type": "response.output_text.delta", "delta": "hi"}),
            event({"type": "response.completed", "response": {
                "usage": {"input_tokens": 2, "output_tokens": 1}}}),
        ], content_type="text/event-stream")
        self.assertIsNone(self.send(response, body))
        self.assertEqual(self.store.completed[-1],
                         (1, "ok", {"input_tokens": 2, "output_tokens": 1}))

    def test_allowed_local_tool_shapes_and_forbidden_remote_inputs(self):
        result = {"id": "resp_2", "status": "completed", "usage": {}, "output": []}
        allowed = [
            {"type": "function", "name": "local_fn"},
            {"type": "custom", "name": "local_custom"},
            {"type": "namespace", "name": "local", "tools": [
                {"type": "function", "name": "nested_fn"},
                {"type": "custom", "name": "nested_custom"},
            ]},
        ]
        self.send(Response(raw=json.dumps(result).encode()),
                  {"model": self.cfg.model, "input": "x", "tools": allowed})
        for body, category in (
            ({"model": self.cfg.model, "input": "x", "tools": [{"type": "web_search"}]},
             "remote_tool_denied"),
            ({"model": self.cfg.model, "input": "x", "tools": [{"type": "namespace", "tools": [{"type": "unknown"}]}]},
             "remote_tool_denied"),
            ({"model": self.cfg.model, "input": "x", "previous_response_id": "resp_old"},
             "remote_state_denied"),
            ({"model": self.cfg.model, "input": {"type": "input_image", "image_url": "x"}},
             "remote_content_denied"),
        ):
            with self.subTest(category=category):
                with self.assertRaises(ProviderError) as caught:
                    self.provider._validate(body)
                self.assertEqual(caught.exception.category, category)

    def test_model_and_error_categories_are_strict(self):
        with self.assertRaises(ProviderError) as caught:
            self.provider._validate({"model": "other-model", "input": "x"})
        self.assertEqual(caught.exception.category, "model_denied")
        cases = ((401, {}, "auth"), (402, {}, "quota"), (429, {}, "rate_limit"),
                 (500, {}, "upstream"),
                 (400, {"error": {"code": "context_length_exceeded"}}, "provider_context"),
                 (400, {"message": "invalid_api_key server_error"}, "provider_request"))
        for status, payload, expected in cases:
            with self.subTest(status=status):
                self.assertEqual(error_category(status, json.dumps(payload).encode()), expected)

    def test_http_failure_is_categorized_and_recorded(self):
        with self.assertRaises(ProviderError) as caught:
            self.send(Response(status=429, raw=b'{"error":{"code":"rate_limit_exceeded"}}'),
                      {"model": self.cfg.model, "input": "x"})
        self.assertEqual(caught.exception.category, "rate_limit")
        self.assertEqual(self.store.completed[-1][1], "rate_limit")


if __name__ == "__main__":
    unittest.main()
