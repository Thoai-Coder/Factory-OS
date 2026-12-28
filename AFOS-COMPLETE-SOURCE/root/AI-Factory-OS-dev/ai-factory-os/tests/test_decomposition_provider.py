"""Real provider implementation with simulated HTTPS transport."""

import json
import tempfile
import unittest

from unittest.mock import Mock, patch

from ai_factory.config import Config
from ai_factory.store import Store
from ai_factory.provider import Orimise, ProviderError
from ai_factory.runner import Result
from ai_factory.controller import Controller


class StalledRunner:

    def execute(self, task, session, workspace, prompt):
        return Result("context_rotate")

    def verify(self, task, workspace):
        raise AssertionError("Unexpected verification")


def proposal():
    return {
        "action": "decompose",
        "children": [
            {
                "key": "a",
                "title": "First component",
                "objective": "Implement component A",
                "acceptance": "A tests pass",
                "depends_on": []
            },
            {
                "key": "b",
                "title": "Second component",
                "objective": "Implement component B",
                "acceptance": "B tests pass",
                "depends_on": ["a"]
            }
        ]
    }


class DecompositionProviderTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.store = Store(self.tmp.name)

        self.cfg = Config(
            mode="nghimmo",
            engine="codex",
            base_url="https://api.nghimmo.com/v1",
            model="gpt-6.3-astra",
            key_file="offline-fixture-only",
            auto_backup=False
        )

        project = self.store.project(
            "Provider fixture",
            "Complete component integration"
        )

        self.task = self.store.submit(
            project,
            "Parent",
            "Build complete application",
            "work",
            2
        )

        self.provider = object.__new__(Orimise)
        self.provider.cfg = self.cfg
        self.provider.store = self.store
        self.provider.key = "offline-fixture-secret"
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

        with self.store.tx() as c:
            self.store.put(
                c,"adaptive_decomposition",1
            )

    def response(self, output):
        return {
            "status": "completed",
            "output": output,
            "usage": {
                "input_tokens": 20,
                "output_tokens": 10
            }
        }

    def transport(self, payload):
        connection = Mock()
        response = Mock()

        response.status = 200

        response.read1.side_effect = [
            json.dumps(payload).encode(),
            b""
        ]

        connection.getresponse.return_value = response

        return connection

    def valid_response(self):
        return self.response([
            {
                "type": "message",
                "content": [
                    {
                        "type": "output_text",
                        "text": json.dumps(proposal())
                    }
                ]
            }
        ])

    def test_task_scoped_provider_decision(self):
        self.store.claim()

        connection = self.transport(
            self.valid_response()
        )

        with patch(
            "ai_factory.provider.http.client.HTTPSConnection",
            return_value=connection
        ):
            result = self.provider.decide(
                "Fixture decomposition",
                task=self.task
            )

        self.assertEqual(
            result["action"],"decompose"
        )

        rows = self.store.read(
            "SELECT * FROM api_requests"
        )

        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["task_id"],self.task)
        self.assertIsNone(rows[0]["session_id"])
        self.assertEqual(rows[0]["status"],"ok")

    def test_malformed_output_item_rejected(self):
        self.store.claim()

        connection = self.transport(
            self.response(["invalid item"])
        )

        with patch(
            "ai_factory.provider.http.client.HTTPSConnection",
            return_value=connection
        ):
            with self.assertRaises(ProviderError) as context:
                self.provider.decide(
                    "Fixture",task=self.task
                )

        self.assertEqual(
            context.exception.category,
            "invalid_plan"
        )

    def test_non_string_output_text_rejected(self):
        self.store.claim()

        connection = self.transport(
            self.response([
                {
                    "type": "message",
                    "content": [
                        {
                            "type": "output_text",
                            "text": None
                        }
                    ]
                }
            ])
        )

        with patch(
            "ai_factory.provider.http.client.HTTPSConnection",
            return_value=connection
        ):
            with self.assertRaises(ProviderError) as context:
                self.provider.decide(
                    "Fixture",task=self.task
                )

        self.assertEqual(
            context.exception.category,
            "invalid_plan"
        )

    def test_controller_fallback_with_real_provider(self):
        connection = self.transport(
            self.valid_response()
        )

        controller = Controller(
            self.cfg,
            self.store,
            self.provider,
            StalledRunner()
        )

        with patch(
            "ai_factory.provider.http.client.HTTPSConnection",
            return_value=connection
        ):
            controller.tick()

        self.assertEqual(
            self.store.task(self.task)["reason"],
            "waiting_children"
        )

        self.assertEqual(
            len(self.store.read(
                "SELECT * FROM task_graph_nodes"
            )),
            2
        )

    def test_unexpected_transport_error_does_not_crash_controller(self):
        connection = Mock()
        response = Mock()

        response.status = 200

        response.read1.side_effect = RuntimeError(
            "private-fixture-error-body"
        )

        connection.getresponse.return_value = response

        controller = Controller(
            self.cfg,
            self.store,
            self.provider,
            StalledRunner()
        )

        with patch(
            "ai_factory.provider.http.client.HTTPSConnection",
            return_value=connection
        ):
            controller.tick()

        self.assertEqual(
            self.store.task(self.task)["status"],
            "blocked"
        )

        rows = self.store.read("""
            SELECT message FROM events
            WHERE kind='decomposition_internal_error'
        """)

        self.assertEqual(len(rows),1)

        diagnostic = json.loads(
            rows[0]["message"]
        )

        self.assertEqual(
            diagnostic["exception_type"],
            "RuntimeError"
        )

        self.assertNotIn(
            "private-fixture-error-body",
            json.dumps(self.store.read(
                "SELECT * FROM events"
            ))
        )

        usage = self.store.read(
            "SELECT status FROM api_requests"
        )

        self.assertEqual(
            usage[0]["status"],
            "ambiguous"
        )


if __name__ == "__main__":
    unittest.main()
