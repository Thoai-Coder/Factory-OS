import json
import tempfile
import unittest

from types import SimpleNamespace
from unittest.mock import patch

from ai_factory.config import Config
from ai_factory.runner import (
    CodexRunner,
    parse_codex_handoff
)
from ai_factory.store import Store


def message(text):
    return json.dumps({
        "type": "item.completed",
        "item": {
            "type": "agent_message",
            "text": text
        }
    }).encode()


class HandoffParserTests(unittest.TestCase):

    def test_valid_done_handoff(self):
        result, reason = parse_codex_handoff(
            message('{"action":"done","summary":"complete"}')
        )

        self.assertEqual(result.reason, "ok")
        self.assertEqual(result.action, "done")
        self.assertEqual(reason, "")

    def test_valid_continue_handoff(self):
        result, reason = parse_codex_handoff(
            message('{"action":"continue","summary":"progress"}')
        )

        self.assertEqual(result.action, "continue")
        self.assertEqual(reason, "")

    def test_missing_agent_message(self):
        result, reason = parse_codex_handoff(
            b'{"type":"turn.completed"}'
        )

        self.assertEqual(result.reason, "invalid_handoff")
        self.assertEqual(reason, "agent_message_missing")

    def test_missing_text(self):
        result, reason = parse_codex_handoff(message(None))

        self.assertEqual(result.reason, "invalid_handoff")
        self.assertEqual(reason, "agent_message_text_missing")

    def test_empty_message(self):
        result, reason = parse_codex_handoff(message("  "))

        self.assertEqual(result.reason, "invalid_handoff")
        self.assertEqual(reason, "agent_message_empty")

    def test_invalid_json(self):
        result, reason = parse_codex_handoff(
            message("ordinary model response")
        )

        self.assertEqual(result.reason, "invalid_handoff")
        self.assertEqual(reason, "handoff_json_invalid")

    def test_invalid_schema(self):
        result, reason = parse_codex_handoff(
            message('{"action":"unknown","summary":"test"}')
        )

        self.assertEqual(result.reason, "invalid_handoff")
        self.assertEqual(reason, "handoff_schema_invalid")

    def test_invalid_final_message_does_not_accept_previous(self):
        raw = b"\n".join([
            message('{"action":"done","summary":"old"}'),
            message("invalid final message")
        ])

        result, reason = parse_codex_handoff(raw)

        self.assertEqual(result.reason, "invalid_handoff")
        self.assertEqual(reason, "handoff_json_invalid")

    def test_invalid_handoff_diagnostic_redacts_text(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)

            project = store.project("handoff", "Offline fixture")

            task = store.submit(
                project, "test", "verification", "work", 1
            )

            runner = object.__new__(CodexRunner)
            runner.store = store
            runner.cfg = Config()

            gateway = SimpleNamespace(
                rotation_reason="",
                failure=""
            )

            raw = message("PRIVATE_FIXTURE_CONTENT")

            with patch(
                "ai_factory.runner.bounded_process",
                return_value=(0, raw, "")
            ):
                result = runner._run(
                    [], {"id": task}, gateway
                )

            self.assertEqual(result.reason, "invalid_handoff")

            rows = store.read(
                "SELECT message FROM events "
                "WHERE kind='codex_handoff_diagnostic'"
            )

            self.assertEqual(len(rows), 1)

            report = json.loads(rows[0]["message"])

            self.assertEqual(
                report["handoff_error"], "handoff_json_invalid"
            )

            self.assertNotIn(
                "PRIVATE_FIXTURE_CONTENT", rows[0]["message"]
            )


class TemporaryHandoffNoticeTests(unittest.TestCase):

    def test_temporary_notice_is_upstream(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            project = store.project("notice", "Offline fixture")
            task = store.submit(
                project, "test", "verification", "work", 1
            )

            runner = object.__new__(CodexRunner)
            runner.store = store
            runner.cfg = Config()

            gateway = SimpleNamespace(
                rotation_reason="", failure=""
            )

            notices = (
                "Temporary server-side issue on this turn",
                "Temporary server-side issue on this turn — just resend. No need to /compact, /clear or switch model.",
                "ordinary invalid response",
                '{"action":"done","summary":"complete"}',
            )

            expected = (
                "upstream",
                "upstream",
                "invalid_handoff",
                "ok",
            )

            for text, reason in zip(notices, expected):
                with self.subTest(text=text):
                    with patch(
                        "ai_factory.runner.bounded_process",
                        return_value=(0, message(text), "")
                    ):
                        result = runner._run(
                            [], {"id": task}, gateway
                        )

                    self.assertEqual(result.reason, reason)
