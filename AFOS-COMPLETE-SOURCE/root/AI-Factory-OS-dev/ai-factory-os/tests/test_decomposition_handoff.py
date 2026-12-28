"""Offline tests for the extended worker handoff contract."""

import json
import unittest

from ai_factory.runner import parse_codex_handoff


def event(data):
    return json.dumps({
        "type": "item.completed",
        "item": {
            "type": "agent_message",
            "text": json.dumps(data)
        }
    }).encode()


def proposal():
    return {
        "action": "decompose",
        "summary": "Split large task",
        "children": [
            {
                "key": "a",
                "title": "Component A",
                "objective": "Implement A",
                "acceptance": "A tests pass",
                "depends_on": []
            },
            {
                "key": "b",
                "title": "Component B",
                "objective": "Implement B",
                "acceptance": "B tests pass",
                "depends_on": ["a"]
            }
        ]
    }


class DecompositionHandoffTests(unittest.TestCase):

    def test_authorized_decomposition(self):
        data = proposal()

        result, reason = parse_codex_handoff(
            event(data),
            allow_decomposition=True
        )

        self.assertEqual(result.reason, "ok")
        self.assertEqual(result.action, "decompose")
        self.assertEqual(
            result.decomposition,
            {"children": data["children"]}
        )

    def test_decomposition_disabled_by_default(self):
        result, reason = parse_codex_handoff(
            event(proposal())
        )

        self.assertEqual(
            result.reason, "invalid_handoff"
        )

    def test_invalid_child_count(self):
        data = proposal()
        data["children"] = []

        result, reason = parse_codex_handoff(
            event(data),
            allow_decomposition=True
        )

        self.assertEqual(
            result.reason, "invalid_handoff"
        )

    def test_extended_done_handoff(self):
        result, reason = parse_codex_handoff(
            event({
                "action": "done",
                "summary": "Verified",
                "children": []
            }),
            allow_decomposition=True
        )

        self.assertEqual(result.reason, "ok")
        self.assertEqual(result.action, "done")

    def test_done_cannot_smuggle_children(self):
        data = proposal()
        data["action"] = "done"

        result, reason = parse_codex_handoff(
            event(data),
            allow_decomposition=True
        )

        self.assertEqual(
            result.reason, "invalid_handoff"
        )

    def test_legacy_handoff_preserved(self):
        result, reason = parse_codex_handoff(
            event({
                "action": "continue",
                "summary": "Saved progress"
            })
        )

        self.assertEqual(result.reason, "ok")
        self.assertEqual(result.action, "continue")

    def test_unknown_top_level_field_rejected(self):
        data = proposal()
        data["unsafe_command"] = "unexpected"

        result, reason = parse_codex_handoff(
            event(data),
            allow_decomposition=True
        )

        self.assertEqual(
            result.reason, "invalid_handoff"
        )


if __name__ == "__main__":
    unittest.main()
