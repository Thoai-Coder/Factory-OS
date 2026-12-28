import json
import tempfile
import unittest

from pathlib import Path

from ai_factory.runner import parse_readonly_handoff
from ai_factory.source_evidence import readonly_evidence_lines
from ai_factory.graph_execution import verify_readonly_evidence
from ai_factory.store import Store
from ai_factory.workspace import inventory


def message(summary):

    return json.dumps({
        "type":"item.completed",
        "item":{
            "type":"agent_message",
            "text":json.dumps({"summary":summary})
        }
    }).encode()


class SourceEvidenceV4Tests(unittest.TestCase):

    def long_summary(self):

        findings = [
            "FINDING: "+("state recovery condition "*12).strip()
            for _ in range(4)
        ]

        return "\n".join(
            findings+
            ["EVIDENCE graph.py:1 | STATE = 'queued'"]
        )

    def test_long_verified_findings(self):

        summary = self.long_summary()

        self.assertGreater(len(summary),1000)
        self.assertLessEqual(len(summary),1600)

        result,error = parse_readonly_handoff(
            message(summary)
        )

        self.assertEqual(error,"")
        self.assertEqual(result.reason,"ok")
        self.assertEqual(result.summary,summary)

    def test_multiple_findings(self):

        summary = (
            "FINDING: State is persisted.\n"
            "FINDING: Recovery restores state.\n"
            "EVIDENCE graph.py:1 | STATE = 'queued'"
        )

        self.assertIsNotNone(
            readonly_evidence_lines(summary)
        )

    def test_nine_citations_rejected(self):

        summary = "\n".join(
            ["FINDING: Recovery state identified."]+
            [
                f"EVIDENCE graph.py:{i} | STATE"
                for i in range(1,10)
            ]
        )

        self.assertIsNone(
            readonly_evidence_lines(summary)
        )

    def test_extra_prose_rejected(self):

        summary = (
            "Here is my conclusion:\n"
            "FINDING: State is persisted.\n"
            "EVIDENCE graph.py:1 | STATE"
        )

        self.assertIsNone(
            readonly_evidence_lines(summary)
        )

    def test_independent_verifier_accepts_extended_evidence(self):

        with tempfile.TemporaryDirectory() as directory:

            workspace = Path(directory)

            (workspace/"graph.py").write_text(
                "STATE = 'queued'\n"
            )

            ok,evidence = verify_readonly_evidence(
                workspace,
                "a"*64,
                "a"*64,
                self.long_summary(),
                inventory(workspace)
            )

            self.assertTrue(ok)

            self.assertEqual(
                evidence,
                "source_reference_verified=1;semantic_review_pending"
            )

    def test_extended_memory_preserved(self):

        with tempfile.TemporaryDirectory() as directory:

            store = Store(directory)

            project = store.project(
                "V4 memory fixture",
                "Preserve verified findings."
            )

            with store.tx() as c:

                task_id = store.add_task(
                    c,project,
                    "Read source",
                    "Inspect source. Do not edit files.",
                    "work","v4-memory-fixture",1
                )

            task = store.claim()

            self.assertEqual(task["id"],task_id)

            with store.tx() as c:
                c.execute(
                    "UPDATE tasks SET last_hash=? WHERE id=?",
                    ("a"*64,task_id)
                )

            evidence = (
                "source_reference_verified=1;semantic_review_pending"
            )

            summary = (
                "verified step; "+evidence+
                "; untrusted worker note: "+
                self.long_summary()
            )

            store.finish(
                task_id,"succeeded",evidence,summary
            )

            row = store.read("""
                SELECT summary FROM memories
                WHERE task_id=?
            """,(task_id,))[0]

            self.assertEqual(row["summary"],summary)


if __name__ == "__main__":
    unittest.main()
