import json
import unittest

from types import SimpleNamespace

from ai_factory.runner import (
    handoff_shape,
    recover_readonly_handoff
)


FINDING = "FINDING: Recovery function exists."
EVIDENCE = "EVIDENCE recovery.py:1 | def recover():"

SUMMARY = FINDING+"\n"+EVIDENCE


def message(text):

    return json.dumps({
        "type":"item.completed",
        "item":{
            "type":"agent_message",
            "text":text
        }
    }).encode()


class ReadonlyHandoffRecoveryTests(unittest.TestCase):

    def test_shape_excludes_model_content(self):

        raw = message(json.dumps({
            "action":"unexpected",
            "summary":"PRIVATE_MARKER",
            "PRIVATE_FIELD":"PRIVATE_VALUE"
        }))

        report = json.dumps(handoff_shape(raw))

        self.assertNotIn("PRIVATE",report)
        self.assertIn("unknown_field_count",report)

    def test_exact_evidence_needs_no_api(self):

        result,status = recover_readonly_handoff(
            message(SUMMARY),
            SimpleNamespace(),1
        )

        self.assertEqual(result.reason,"ok")
        self.assertEqual(
            status,"deterministic_recovery"
        )

    def test_prose_without_evidence_rejected(self):

        result,status = recover_readonly_handoff(
            message("Task complete"),
            SimpleNamespace(),1
        )

        self.assertEqual(
            result.reason,"invalid_handoff"
        )

    def test_formatter_preserves_original_evidence(self):

        provider = SimpleNamespace(
            decide=lambda *args,**kwargs:{
                "action":"done",
                "summary":SUMMARY
            }
        )

        result,status = recover_readonly_handoff(
            message("Result:\n"+SUMMARY),
            provider,1
        )

        self.assertEqual(result.reason,"ok")

        self.assertEqual(
            status,"provider_format_recovery"
        )

    def test_formatter_cannot_invent_quote(self):

        provider = SimpleNamespace(
            decide=lambda *args,**kwargs:{
                "action":"done",
                "summary":SUMMARY.replace(
                    "def recover():",
                    "def invented():"
                )
            }
        )

        result,status = recover_readonly_handoff(
            message("Result:\n"+SUMMARY),
            provider,1
        )

        self.assertEqual(
            result.reason,"invalid_handoff"
        )

        self.assertEqual(
            status,"formatter_added_facts"
        )

    def test_continue_cannot_become_done(self):

        result,status = recover_readonly_handoff(
            message(json.dumps({
                "action":"continue",
                "summary":SUMMARY
            })),
            SimpleNamespace(),1
        )

        self.assertEqual(
            result.reason,"invalid_handoff"
        )


if __name__=="__main__":
    unittest.main()
