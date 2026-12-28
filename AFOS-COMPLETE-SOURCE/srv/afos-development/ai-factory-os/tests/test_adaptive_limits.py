import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ai_factory.adaptive_limits import (
    ContextPolicy, MetadataCache, advertised_context_from_models,
    calculate_limits,
)
from ai_factory.config import Config
from ai_factory.provider import Orimise, ProviderError
from ai_factory.store import Store


def metadata(model="m-one", context=300_000):
    return {"data": [{"id": model, "context_window": context}]}


class AdaptiveLimitsTests(unittest.TestCase):
    def test_store_boundary_uses_validated_rotation_limit(self):
        with tempfile.TemporaryDirectory() as root:
            store = Store(root)
            cfg = Config()
            project = store.project("limits", "offline")
            task = store.submit(project, "limits", "offline", "work", 1)
            store.claim()
            session = store.new_session(task)
            request = store.reserve(cfg, task, session, "fixture", 10)
            store.complete_request(request, "ok", {
                "input_tokens": 100,
                "output_tokens": 50,
            })
            limits = SimpleNamespace(rotate_tokens=120)
            self.assertTrue(store.session_boundary(cfg, session, limits))
            self.assertFalse(store.session_boundary(cfg, session,
                                                    SimpleNamespace(rotate_tokens=200)))

    def test_context_windows_and_percentage_thresholds(self):
        for size in (128_000, 200_000, 300_000, 600_000, 1_000_000, 2_000_000):
            result = calculate_limits(provider="p", model="m",
                advertised_context_tokens=size, verified_context_tokens=size,
                configured_context_tokens=size, max_output_tokens=8192,
                max_payload_bytes=200_000, policy=ContextPolicy(), now=1)
            self.assertEqual(result.effective_context_tokens, size)
            self.assertEqual(result.context_limit_tokens, size * 90 // 100)
            self.assertEqual(result.auto_compact_tokens, size * 70 // 100)
            self.assertEqual(result.rotate_tokens, size * 60 // 100)
            self.assertEqual(result.max_payload_bytes, 180_000)

    def test_advertised_and_effective_are_distinct_operator_caps_hold(self):
        result = calculate_limits(provider="p", model="m",
            advertised_context_tokens=2_000_000, verified_context_tokens=300_000,
            configured_context_tokens=600_000, max_output_tokens=5000,
            max_payload_bytes=100_000, policy=ContextPolicy())
        self.assertEqual(result.advertised_context_tokens, 2_000_000)
        self.assertEqual(result.verified_context_tokens, 300_000)
        self.assertEqual(result.effective_context_tokens, 300_000)
        self.assertEqual(result.max_output_tokens, 5000)

    def test_percentage_validation(self):
        for changes in ({"context_window_percent": 0},
                        {"max_payload_percent": 101},
                        {"auto_compact_percent": True},
                        {"context_rotate_percent": 70}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                ContextPolicy(**changes)

    def test_metadata_malformed_or_missing_fails_closed(self):
        for payload in ({}, {"data": []}, {"data": [{"id": "m-one"}]},
                        {"data": [{"id": "m-one", "context_window": True}]},
                        {"data": [{"id": "m-one", "context_window": 300000},
                                  {"id": "m-one", "context_window": 300000}]}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                advertised_context_from_models(payload, "m-one")

    def test_config_loads_legacy_and_policy_without_budget_changes(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "config.toml"
            path.write_text("[controller]\nmax_requests_per_day=17\n", encoding="utf-8")
            cfg = Config.load(path)
            self.assertEqual(cfg.max_requests_per_day, 17)
            self.assertEqual(cfg.context_policy.context_window_percent, 90)
            self.assertEqual(cfg.adaptive_limits().effective_context_tokens, 1_000_000)
            path.write_text("[context_policy]\ncontext_window_percent=89\n", encoding="utf-8")
            self.assertEqual(Config.load(path).context_policy.context_window_percent, 89)

    def test_provider_metadata_cache_isolated_by_provider_and_model(self):
        cache = MetadataCache()
        cache.put("p1", "m", 128_000, 10)
        cache.put("p2", "m", 600_000, 10)
        self.assertEqual(cache.get("p1", "m", 20, 3600), 128_000)
        self.assertEqual(cache.get("p2", "m", 20, 3600), 600_000)
        self.assertIsNone(cache.get("p1", "other", 20, 3600))
        self.assertIsNone(cache.get("p1", "m", 3611, 3600))

    def test_refresh_switches_model_and_malformed_response_fails_closed(self):
        cfg = SimpleNamespace(mode="p", model="m-one", base_url="https://example.test/v1",
            context_policy=ContextPolicy(), key_file="unused",
            adaptive_limits=lambda advertised=None: calculate_limits(provider="p",
                model=cfg.model, advertised_context_tokens=advertised or 200_000,
                verified_context_tokens=None, configured_context_tokens=2_000_000,
                max_output_tokens=4096, max_payload_bytes=200_000,
                policy=ContextPolicy()))
        # use a stable config object with a model-switched provider instance
        class Response:
            status = 200
            def __init__(self, body): self.body = body
            def read(self, _): return self.body
        class Connection:
            def __init__(self, body): self.body = body
            def request(self, *args, **kwargs): pass
            def getresponse(self): return Response(self.body)
            def close(self): pass
        provider = Orimise.__new__(Orimise)
        provider.cfg = cfg
        provider.key = "mock-key"
        with patch("ai_factory.provider.http.client.HTTPSConnection",
                   return_value=Connection(json.dumps(metadata(context=600_000)).encode())):
            limits = provider.refresh_limits(force=True)
        self.assertEqual(limits.advertised_context_tokens, 600_000)
        cfg.model = "m-two"
        with patch("ai_factory.provider.http.client.HTTPSConnection",
                   return_value=Connection(b'{"data":[{"id":"m-two","context_window":0}]}')):
            with self.assertRaises(ProviderError):
                provider.refresh_limits(force=True)

    def test_payload_bytes_are_independent_from_context_tokens(self):
        policy = ContextPolicy(max_payload_percent=50)
        result = calculate_limits(provider="p", model="m",
            advertised_context_tokens=2_000_000, verified_context_tokens=None,
            configured_context_tokens=2_000_000, max_output_tokens=4096,
            max_payload_bytes=200_000, policy=policy)
        self.assertEqual(result.max_payload_bytes, 100_000)
        self.assertEqual(result.effective_context_tokens, 2_000_000)


if __name__ == "__main__":
    unittest.main()
