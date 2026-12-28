import tempfile
import unittest

from pathlib import Path
from types import SimpleNamespace

from ai_factory.graph_execution import (
    verify_readonly_evidence,
    is_readonly_graph_task
)
from ai_factory.config import Config
from ai_factory.controller import Controller
from ai_factory.graph_store import persist_decomposition
from ai_factory.runner import Result
from ai_factory.store import Store
from ai_factory.workspace import Workspace,inventory


class SourceEvidenceTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.path = Path(self.tmp.name)

        (self.path/"recovery.py").write_text(
            "def recover():\n"
            "    return True\n"
        )

        self.initial = "a"*64

        self.summary = (
            "FINDING: Recovery function exists.\n"
            "EVIDENCE recovery.py:1 | def recover():"
        )

    def verify(self,summary=None,digest=None):

        return verify_readonly_evidence(
            self.path,
            self.initial,
            digest or self.initial,
            self.summary if summary is None else summary,
            inventory(self.path)
        )

    def test_valid_source_evidence(self):
        ok,evidence = self.verify()

        self.assertTrue(ok)
        self.assertIn(
            "semantic_review_pending",evidence
        )

    def test_unknown_file_rejected(self):
        ok,_ = self.verify(
            self.summary.replace(
                "recovery.py","missing.py"
            )
        )
        self.assertFalse(ok)

    def test_wrong_line_rejected(self):
        ok,_ = self.verify(
            self.summary.replace(":1 |",":2 |")
        )
        self.assertFalse(ok)

    def test_invented_quote_rejected(self):
        ok,_ = self.verify(
            self.summary.replace(
                "def recover():","def invented():"
            )
        )
        self.assertFalse(ok)

    def test_changed_workspace_rejected(self):
        ok,evidence = self.verify(
            digest="b"*64
        )

        self.assertFalse(ok)

        self.assertEqual(
            evidence,"readonly_workspace_changed"
        )

    def test_finding_without_evidence_rejected(self):
        ok,_ = self.verify(
            "FINDING: Task completed."
        )
        self.assertFalse(ok)


class ReadonlyControllerTests(unittest.TestCase):

    def test_readonly_task_uses_source_verifier(self):

        with tempfile.TemporaryDirectory() as folder:

            store = Store(folder)
            work = Workspace(store.root)

            project = store.project(
                "Readonly fixture",
                "Inspect recovery implementation."
            )

            workspace = work.path(project)

            (workspace/"recovery.py").write_text(
                "def recover(): return True\n"
            )

            with store.tx() as c:

                parent = store.add_task(
                    c,project,"Parent",
                    "Review recovery implementation",
                    "work","readonly-root",2
                )

                store.put(
                    c,"adaptive_decomposition",1
                )

            children = persist_decomposition(
                store,parent,
                {"children":[
                    {
                        "key":"inspect",
                        "title":"Inspect recovery",
                        "objective":
                            "Inspect recovery.py. Do not edit files.",
                        "acceptance":
                            "Identify source implementation.",
                        "depends_on":[]
                    },
                    {
                        "key":"integrate",
                        "title":"Review findings",
                        "objective":
                            "Review verified recovery findings.",
                        "acceptance":
                            "Review the evidence.",
                        "depends_on":["inspect"]
                    }
                ]}
            )

            observed = []

            def execute(task,session,workspace,prompt):

                observed.append(task)

                return Result(
                    "ok","done",
                    "FINDING: Recovery function exists.\n"
                    "EVIDENCE recovery.py:1 | def recover():"
                )

            def forbidden_verify(*args,**kwargs):
                raise AssertionError(
                    "Read-only task must use source verifier"
                )

            runner = SimpleNamespace(
                execute=execute,
                verify=forbidden_verify
            )

            controller = Controller(
                Config(),store,
                SimpleNamespace(),runner
            )

            task = store.claim()

            self.assertEqual(
                task["id"],children["inspect"]
            )

            self.assertTrue(
                is_readonly_graph_task(store,task["id"])
            )

            controller.execute(task)

            result = store.task(task["id"])

            self.assertEqual(
                result["status"],"succeeded"
            )

            self.assertIn(
                "source_reference_verified",
                result["reason"]
            )

            self.assertTrue(
                observed[0]["_graph_readonly"]
            )

            self.assertFalse(
                observed[0]["_allow_decomposition"]
            )


if __name__ == "__main__":
    unittest.main()
