import tempfile
import unittest

from pathlib import Path
from types import SimpleNamespace

from ai_factory.graph_execution import (
    is_readonly_graph_task,
    collect_verified_child_evidence
)
from ai_factory.workspace import inventory


class GraphIntegrationV4Tests(unittest.TestCase):

    def classify(self,objective,acceptance):

        store = SimpleNamespace(
            read=lambda *args:[{
                "raw_objective":objective,
                "acceptance":acceptance
            }]
        )

        return is_readonly_graph_task(store,1)

    def test_inspection_only_objective(self):

        self.assertTrue(self.classify(
            "Inspect only source files.",
            "Identify restart conditions."
        ))

    def test_no_write_acceptance(self):

        self.assertTrue(self.classify(
            "Trace resume decision conditions.",
            "Cite source locations; make no edits."
        ))

    def test_source_inspection_acceptance(self):

        self.assertTrue(self.classify(
            "Locate persisted worker state.",
            "Report paths based on source inspection only."
        ))

    def test_negated_edits_in_compound_objective(self):

        self.assertTrue(self.classify(
            "Inspect recovery code. Do not inspect unrelated files or make edits.",
            "List relevant paths."
        ))

    def test_protected_test_restriction_is_not_readonly(self):

        self.assertFalse(self.classify(
            "Implement recovery and add new regression tests.",
            "Preserve protected tests without editing their contents."
        ))

    def test_explicit_no_edit_objective(self):

        self.assertTrue(self.classify(
            "Inspect graph.py. Do not edit files.",
            "Report graph state definitions."
        ))

    def child_fixture(self,workspace):

        (workspace/"graph.py").write_text(
            "STATE = 'queued'\n"
        )

        return {
            "id":2,
            "title":"Find state definition",
            "status":"succeeded",
            "verified":1,
            "summary":(
                "verified step; untrusted worker note: "
                "FINDING: Queued state is defined.\n"
                "EVIDENCE graph.py:1 | STATE = 'queued'"
            )
        }

    def collect(self,workspace,row):

        store = SimpleNamespace(
            read=lambda *args:[row]
        )

        return collect_verified_child_evidence(
            store,1,workspace,"a"*64,
            inventory(workspace)
        )

    def test_child_evidence_revalidated(self):

        with tempfile.TemporaryDirectory() as directory:

            workspace = Path(directory)
            row = self.child_fixture(workspace)

            result = self.collect(workspace,row)

            self.assertEqual(len(result),1)

            self.assertEqual(result[0]["task_id"],2)

            self.assertIn(
                "source_reference_verified=1",
                result[0]["verification"]
            )

            self.assertTrue(
                result[0]["untrusted_finding"].startswith(
                    "FINDING: "
                )
            )

    def test_invalid_child_source_not_reused(self):

        with tempfile.TemporaryDirectory() as directory:

            workspace = Path(directory)
            row = self.child_fixture(workspace)

            (workspace/"graph.py").write_text(
                "STATE = 'blocked'\n"
            )

            self.assertEqual(
                self.collect(workspace,row),[]
            )

    def test_unverified_child_not_reused(self):

        with tempfile.TemporaryDirectory() as directory:

            workspace = Path(directory)
            row = self.child_fixture(workspace)

            row["verified"] = 0

            self.assertEqual(
                self.collect(workspace,row),[]
            )

    def test_incomplete_child_not_reused(self):

        with tempfile.TemporaryDirectory() as directory:

            workspace = Path(directory)
            row = self.child_fixture(workspace)

            row["status"] = "blocked"

            self.assertEqual(
                self.collect(workspace,row),[]
            )


if __name__ == "__main__":
    unittest.main()
