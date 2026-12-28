"""Controlled recovery of an interrupted task-scoped planner."""

import tempfile
import unittest

from ai_factory.config import Config
from ai_factory.store import Store
from ai_factory.controller import Controller
from ai_factory.cli import main as cli_main


class Planner:
    def __init__(self,cfg,store):
        self.cfg=cfg
        self.store=store
        self.calls=0

    def decide(self,prompt,*,task=None):
        self.calls += 1

        request=self.store.reserve(
            self.cfg,task,None,"offline_fixture",10
        )

        self.store.complete_request(
            request,"ok",
            {"input_tokens":10,"output_tokens":5}
        )

        return {
            "action":"decompose",
            "children":[
                {
                    "key":"a",
                    "title":"First component",
                    "objective":"Implement first component",
                    "acceptance":"First tests pass",
                    "depends_on":[]
                },
                {
                    "key":"b",
                    "title":"Second component",
                    "objective":"Implement second component",
                    "acceptance":"Second tests pass",
                    "depends_on":["a"]
                }
            ]
        }


class FallbackRetryTests(unittest.TestCase):

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.store=Store(self.tmp.name)
        self.cfg=Config()

        project=self.store.project(
            "Fallback recovery fixture",
            "Implement component integration"
        )

        self.id=self.store.submit(
            project,
            "Parent",
            "Build complete application",
            "work",2
        )

        self.store.claim()

        request=self.store.reserve(
            self.cfg,
            self.id,
            None,
            "controller",
            10
        )

        self.store.complete_request(
            request,"ambiguous"
        )

        with self.store.tx() as c:
            self.store.event(
                c,self.id,
                "decomposition_fallback_requested",
                "offline fixture"
            )

        self.store.finish(
            self.id,"blocked","controller_crash"
        )

        self.assertEqual(cli_main([
            "--state",self.tmp.name,
            "retry",str(self.id)
        ]),0)

        self.task=self.store.claim()

        self.project=self.store.read(
            "SELECT * FROM projects WHERE id=?",
            (project,)
        )[0]

        self.planner=Planner(
            self.cfg,self.store
        )

        self.controller=Controller(
            self.cfg,
            self.store,
            self.planner,
            __import__("types").SimpleNamespace()
        )

        self.workspace=self.controller.workspace.path(
            project
        )

    def attempt(self):
        return self.controller._attempt_context_decomposition(
            self.task,
            self.project,
            self.workspace
        )

    def test_previous_request_requires_authorization(self):
        self.assertFalse(self.attempt())

        self.assertEqual(
            self.planner.calls,0
        )

        self.assertEqual(
            len(self.store.read(
                "SELECT * FROM api_requests"
            )),
            1
        )

    def test_authorized_retry_preserves_ledger(self):
        key="decomposition_fallback_retry:"+str(self.id)

        before=self.store.read(
            "SELECT * FROM api_requests"
        )

        with self.store.tx() as c:
            self.store.put(c,key,1)

        self.assertTrue(self.attempt())

        self.assertEqual(
            self.planner.calls,1
        )

        self.assertEqual(
            self.store.setting(key),"0"
        )

        after=self.store.read(
            "SELECT * FROM api_requests ORDER BY id"
        )

        self.assertEqual(after[:1],before)

        self.assertEqual(
            len(self.store.read(
                "SELECT * FROM task_graph_nodes"
            )),
            2
        )


if __name__=="__main__":
    unittest.main()
