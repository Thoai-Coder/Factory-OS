import copy
import json
import unittest

from unittest.mock import Mock, patch

from ai_factory.batch_provider import (
    BatchProvider,
    parse_batch_response,
    build_batch_prompt,
)


def response(patches):
    return {
        "status": "completed",
        "output": [
            {
                "type": "message",
                "role": "assistant",
                "content": [
                    {
                        "type": "output_text",
                        "text": json.dumps(
                            {"patches": patches}
                        ),
                    }
                ],
            }
        ],
    }


def proposal(path="src/a.py"):
    return {
        "path": path,
        "before_sha256": "a" * 64,
        "edits": [
            {
                "old": "value = 1",
                "new": "value = 2",
            }
        ],
    }


class BatchProviderTests(unittest.TestCase):

    def test_single_patch(self):
        self.assertEqual(
            parse_batch_response(
                response([proposal()])
            ),
            [proposal()],
        )

    def test_multiple_patches(self):
        patches = [
            proposal("src/a.py"),
            proposal("src/b.py"),
        ]

        self.assertEqual(
            parse_batch_response(response(patches)),
            patches,
        )

    def test_duplicate_path_denied(self):
        with self.assertRaises(ValueError):
            parse_batch_response(
                response([proposal(), proposal()])
            )

    def test_empty_batch_denied(self):
        with self.assertRaises(ValueError):
            parse_batch_response(response([]))

    def test_batch_limit(self):
        with self.assertRaises(ValueError):
            parse_batch_response(
                response([
                    proposal(f"src/a{i}.py")
                    for i in range(5)
                ])
            )

    def test_extra_field_denied(self):
        item = proposal()
        item["command"] = "invalid"

        with self.assertRaises(ValueError):
            parse_batch_response(response([item]))

    def test_empty_anchor_denied(self):
        item = proposal()
        item["edits"][0]["old"] = ""

        with self.assertRaises(ValueError):
            parse_batch_response(response([item]))

    def test_incomplete_response_denied(self):
        result = response([proposal()])
        result["status"] = "incomplete"

        with self.assertRaises(ValueError):
            parse_batch_response(result)

    def test_tool_call_denied(self):
        result = response([proposal()])
        result["output"].append({
            "type": "function_call",
        })

        with self.assertRaises(ValueError):
            parse_batch_response(result)

    def test_multiple_messages_denied(self):
        result = response([proposal()])

        result["output"].append(
            copy.deepcopy(result["output"][0])
        )

        with self.assertRaises(ValueError):
            parse_batch_response(result)

    def test_reasoning_metadata_ignored(self):
        result = response([proposal()])

        result["output"].insert(
            0,
            {"type": "reasoning"},
        )

        self.assertEqual(
            parse_batch_response(result),
            [proposal()],
        )

    def test_duplicate_json_keys_denied(self):
        result = response([proposal()])

        result["output"][0]["content"][0]["text"] = (
            '{"patches":[],"patches":[]}'
        )

        with self.assertRaises(ValueError):
            parse_batch_response(result)

    def test_large_response_denied(self):
        item = proposal()
        item["edits"][0]["new"] = "a" * 70000

        with self.assertRaises(ValueError):
            parse_batch_response(response([item]))

    def test_export_permission_required(self):
        with self.assertRaisesRegex(
            ValueError,
            "source_export_denied",
        ):
            BatchProvider(
                Mock(),
                task_id=1,
                session_id="session",
                checkpoint="a" * 64,
                workspace=None,
                scope={},
                objective="repair",
            )

    def test_test_repair_denied(self):
        with self.assertRaisesRegex(
            ValueError,
            "batch_test_repair_denied",
        ):
            build_batch_prompt(
                None,
                scope={
                    "editable_new_tests": {
                        "tests/test_new.py"
                    }
                },
                locations={
                    "src/a.py": {
                        "lines": [1]
                    }
                },
                objective="repair",
                feedback={},
            )

    def test_objective_limit(self):
        with self.assertRaisesRegex(
            ValueError,
            "batch_objective_invalid",
        ):
            build_batch_prompt(
                None,
                scope={},
                locations={},
                objective="a" * 4001,
                feedback={},
            )

    def test_locations_limit(self):
        with self.assertRaisesRegex(
            ValueError,
            "batch_locations_invalid",
        ):
            build_batch_prompt(
                None,
                scope={},
                locations={
                    f"src/a{i}.py": {}
                    for i in range(5)
                },
                objective="repair",
                feedback={},
            )

    def test_budget_denied_without_api(self):
        provider = Mock()

        worker = BatchProvider(
            provider,
            task_id=1,
            session_id="session",
            checkpoint="a" * 64,
            workspace=None,
            scope={},
            objective="repair",
            source_export_authorized=True,
        )

        with patch.object(
            worker,
            "can_propose",
            return_value=False,
        ):
            with self.assertRaisesRegex(
                ValueError,
                "batch_budget_or_stop",
            ):
                worker.propose(
                    locations={},
                    feedback={},
                )

        provider.send.assert_not_called()
