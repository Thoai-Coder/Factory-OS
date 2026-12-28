import json
import unittest

from types import SimpleNamespace
from unittest.mock import patch

from ai_factory.runner import (
    CodexRunner,
    parse_readonly_handoff,
    parse_codex_handoff,
    readonly_handoff_schema
)


SUMMARY = (
    "FINDING: Recovery function exists.\n"
    "EVIDENCE recovery.py:1 | def recover():"
)


def message(data):
    text = data if isinstance(data, str) else json.dumps(data)

    return json.dumps({
        "type": "item.completed",
        "item": {
            "type": "agent_message",
            "text": text
        }
    }).encode()


class ReadonlyProtocolV3Tests(unittest.TestCase):

    def test_schema_requires_only_summary(self):
        schema = readonly_handoff_schema()

        self.assertEqual(
            schema["required"], ["summary"]
        )

        self.assertEqual(
            set(schema["properties"]), {"summary"}
        )

        self.assertFalse(schema["additionalProperties"])

    def test_summary_only_accepted(self):
        result, error = parse_readonly_handoff(
            message({"summary": SUMMARY})
        )

        self.assertEqual(error, "")
        self.assertEqual(result.reason, "ok")
        self.assertEqual(result.action, "done")
        self.assertEqual(result.summary, SUMMARY)

    def test_provider_metadata_does_not_control_execution(self):
        result, error = parse_readonly_handoff(
            message({
                "summary": SUMMARY,
                "children": [],
                "provider_metadata": "untrusted",
                "extra_field": "ignored"
            })
        )

        self.assertEqual(error, "")
        self.assertEqual(result.summary, SUMMARY)

    def test_explicit_continue_rejected(self):
        result, _ = parse_readonly_handoff(
            message({
                "action": "continue",
                "summary": SUMMARY
            })
        )

        self.assertEqual(
            result.reason, "invalid_handoff"
        )

    def test_unknown_action_rejected(self):
        result, _ = parse_readonly_handoff(
            message({
                "action": "unexpected",
                "summary": SUMMARY
            })
        )

        self.assertEqual(
            result.reason, "invalid_handoff"
        )

    def test_children_rejected(self):
        result, _ = parse_readonly_handoff(
            message({
                "summary": SUMMARY,
                "children": [{"key": "unexpected"}]
            })
        )

        self.assertEqual(
            result.reason, "invalid_handoff"
        )

    def test_incomplete_evidence_rejected(self):
        for summary in ("", "Task complete", "FINDING: Result"):
            with self.subTest(summary=summary):
                result, _ = parse_readonly_handoff(
                    message({"summary": summary})
                )

                self.assertEqual(
                    result.reason, "invalid_handoff"
                )

    def test_write_protocol_does_not_accept_summary_only(self):
        result, _ = parse_codex_handoff(
            message({"summary": SUMMARY})
        )

        self.assertEqual(
            result.reason, "invalid_handoff"
        )

    def test_runtime_uses_readonly_parser_without_formatter(self):
        runner = object.__new__(CodexRunner)

        runner.cfg = SimpleNamespace(session_seconds=10, min_disk_free_mb=1)

        runner.store = SimpleNamespace(
            may_continue=lambda task_id: True
        )

        runner.provider = SimpleNamespace()

        runner.stopping = lambda: False

        gateway = SimpleNamespace(
            rotation_reason="",
            failure=""
        )

        raw = message({
            "summary": SUMMARY,
            "children": [],
            "provider_metadata": "ignored"
        })

        with patch(
            "ai_factory.runner.bounded_process",
            return_value=(0, raw, "")
        ):
            with patch(
                "ai_factory.runner.recover_readonly_handoff",
                side_effect=AssertionError(
                    "Formatter must not be called"
                )
            ):
                result = runner._run(
                    [],
                    {
                        "id": 1,
                        "_graph_readonly": True
                    },
                    gateway,
                    "."
                )

        self.assertEqual(result.reason, "ok")
        self.assertEqual(result.summary, SUMMARY)


if __name__ == "__main__":
    unittest.main()
