import json
import tempfile
import unittest

from ai_factory.store import Store
from ai_factory.workspace import Workspace
from ai_factory.graph_store import persist_decomposition
from ai_factory.graph_execution import (
    can_expand_graph,
    focused_graph_prompt
)
from ai_factory.runner import parse_codex_handoff


def message(text):
    return json.dumps({
        "type":"item.completed",
        "item":{
            "type":"agent_message",
            "text":text
        }
    }).encode()


class GraphExecutionTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.store = Store(self.tmp.name)
        self.project = self.store.project(
            "Graph execution fixture",
            "Improve recovery regression coverage."
        )

        with self.store.tx() as c:
            self.root = self.store.add_task(
                c,self.project,
                "Parent",
                "Implement parent recovery behavior",
                "work",
                "root",
                2
            )

        self.workspace = Workspace(self.store.root)
        self.path = self.workspace.path(self.project)

    def split(self,parent,prefix):

        return persist_decomposition(
            self.store,parent,
            {"children":[
                {
                    "key":"a",
                    "title":prefix+" A",
                    "objective":
                        "Inspect "+prefix+" recovery module A",
                    "acceptance":"Identify relevant source path A",
                    "depends_on":[]
                },
                {
                    "key":"b",
                    "title":prefix+" B",
                    "objective":
                        "Inspect "+prefix+" recovery module B",
                    "acceptance":"Identify relevant source path B",
                    "depends_on":[]
                }
            ]}
        )

    def test_repeated_unverified_splits_stop(self):

        self.assertTrue(
            can_expand_graph(self.store,self.root)
        )

        first = self.split(self.root,"first")
        second = self.split(first["a"],"second")

        self.assertTrue(
            can_expand_graph(self.store,first["b"])
        )

        self.split(first["b"],"third")

        self.assertFalse(
            can_expand_graph(self.store,second["a"])
        )

        self.assertFalse(
            can_expand_graph(self.store,second["b"])
        )

    def test_focused_prompt_uses_real_source_paths(self):

        child = self.split(self.root,"focused")["a"]

        src = self.path/"src"
        src.mkdir()

        (src/"recovery.py").write_text(
            "def recover(): return True\n"
        )

        project = self.store.read(
            "SELECT * FROM projects WHERE id=?",
            (self.project,)
        )[0]

        prompt = focused_graph_prompt(
            self.store,
            self.store.task(child),
            project,
            self.path,
            "context_rotate"
        )

        self.assertIn("src/recovery.py",prompt)
        self.assertIn("no-edit",prompt)

        self.assertNotIn(
            "Write code and new tests",
            prompt
        )

    def test_legacy_done_in_adaptive_mode(self):

        result,error = parse_codex_handoff(
            message('{"action":"done","summary":"result"}'),
            allow_decomposition=True
        )

        self.assertEqual(error,"")
        self.assertEqual(result.action,"done")

    def test_fenced_json_only(self):

        result,error = parse_codex_handoff(
            message(
                '```json\n'
                '{"action":"done","summary":"result"}\n'
                '```'
            ),
            allow_decomposition=True
        )

        self.assertEqual(error,"")
        self.assertEqual(result.action,"done")

    def test_prose_is_not_a_valid_handoff(self):

        result,error = parse_codex_handoff(
            message(
                'Completed task. '
                '{"action":"done","summary":"result"}'
            ),
            allow_decomposition=True
        )

        self.assertEqual(
            result.reason,"invalid_handoff"
        )

    def test_nonempty_children_rejected_for_done(self):

        result,error = parse_codex_handoff(
            message(json.dumps({
                "action":"done",
                "summary":"result",
                "children":[{"key":"unexpected"}]
            })),
            allow_decomposition=True
        )

        self.assertEqual(
            result.reason,"invalid_handoff"
        )


if __name__ == "__main__":
    unittest.main()
