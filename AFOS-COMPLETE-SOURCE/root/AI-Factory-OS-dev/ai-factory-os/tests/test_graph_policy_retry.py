import tempfile
import unittest

from types import SimpleNamespace

from ai_factory.config import Config
from ai_factory.controller import Controller
from ai_factory.graph_execution import (
    authorize_graph_policy_retry,
    consume_graph_policy_retry,
    authorize_v4_graph_recovery
)
from ai_factory.graph_store import persist_decomposition
from ai_factory.runner import Result
from ai_factory.store import Store
from ai_factory.workspace import Workspace


class GraphPolicyRetryTests(unittest.TestCase):

    def setUp(self):

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.store = Store(self.tmp.name)
        self.work = Workspace(self.store.root)

        self.project = self.store.project(
            "Recovery fixture",
            "Inspect recovery source."
        )

        self.workspace = self.work.path(self.project)

        (self.workspace/"recovery.py").write_text(
            "def recover(): return True\n"
        )

        self.digest = self.work.checkpoint(self.project)

        with self.store.tx() as c:

            root = self.store.add_task(
                c,self.project,
                "Root",
                "Review recovery implementation",
                "work","retry-root",2
            )

            self.store.put(
                c,"adaptive_decomposition",1
            )

        children = persist_decomposition(
            self.store,root,
            {"children":[
                {
                    "key":"inspect",
                    "title":"Inspect source",
                    "objective":
                        "Inspect recovery.py. Do not edit files.",
                    "acceptance":
                        "Identify recovery source.",
                    "depends_on":[]
                },
                {
                    "key":"review",
                    "title":"Review findings",
                    "objective":
                        "Review the source findings.",
                    "acceptance":
                        "Review source evidence.",
                    "depends_on":["inspect"]
                }
            ]},
            allowance=1
        )

        self.task_id = children["inspect"]

        task = self.store.claim()

        self.assertEqual(
            task["id"],self.task_id
        )

        with self.store.tx() as c:
            c.execute("""
                UPDATE tasks SET last_hash=?
                WHERE id=?
            """,(self.digest,self.task_id))

        session = self.store.new_session(self.task_id)

        cfg = Config()

        request = self.store.reserve(
            cfg,self.task_id,session,
            "codex",10
        )

        self.store.complete_request(
            request,"ok",{
                "input_tokens":10,
                "output_tokens":5
            }
        )

        self.store.session_end(
            self.task_id,session,
            "invalid_handoff",self.digest,""
        )

        self.store.finish(
            self.task_id,"blocked","invalid_handoff"
        )

        self.old = self.store.task(self.task_id)

        self.history = self.store.read(
            "SELECT * FROM api_requests ORDER BY id"
        )

    def authorize(self):

        authorize_graph_policy_retry(
            self.store,self.task_id,self.digest
        )

    def test_authorization_preserves_history(self):

        self.authorize()

        task = self.store.task(self.task_id)

        for field in ("attempts","rotations","stale"):
            self.assertEqual(
                task[field],self.old[field]
            )

        self.assertEqual(task["status"],"queued")

        self.assertEqual(
            task["allowance"],
            self.old["attempts"]+1
        )

        self.assertEqual(
            self.store.read(
                "SELECT * FROM api_requests ORDER BY id"
            ),
            self.history
        )

    def test_wrong_digest_rejected(self):

        with self.assertRaises(ValueError):
            authorize_graph_policy_retry(
                self.store,self.task_id,"b"*64
            )

        self.assertEqual(
            self.store.task(self.task_id),
            self.old
        )

    def test_grant_is_single_use(self):

        self.authorize()

        task = self.store.claim()

        self.assertTrue(
            consume_graph_policy_retry(
                self.store,task
            )
        )

        self.assertFalse(
            consume_graph_policy_retry(
                self.store,task
            )
        )

        self.store.finish(
            self.task_id,
            "blocked",
            "invalid_handoff"
        )

        with self.assertRaises(ValueError):
            self.authorize()

    def test_repaired_policy_resumes_exhausted_task(self):

        self.authorize()

        observed = []

        def execute(task,session,workspace,prompt):

            observed.append(task["id"])

            return Result(
                "ok","done",
                "FINDING: Recovery function exists.\n"
                "EVIDENCE recovery.py:1 | def recover():"
            )

        controller = Controller(
            Config(max_no_progress=1),
            self.store,
            SimpleNamespace(),
            SimpleNamespace(execute=execute)
        )

        controller.execute(self.store.claim())

        result = self.store.task(self.task_id)

        self.assertEqual(
            result["status"],"succeeded"
        )

        self.assertEqual(
            result["attempts"],
            self.old["attempts"]+1
        )

        self.assertEqual(
            observed,[self.task_id]
        )

        self.assertEqual(
            self.store.read(
                "SELECT * FROM api_requests ORDER BY id"
            ),
            self.history
        )


    def protocol_probe(self):
        return {
            "version": "readonly-handoff-v2",
            "checkpoint": "a" * 64,
            "requests": 2,
            "source_verified": True
        }

    def consume_original_grant(self):
        self.authorize()

        task = self.store.claim()

        self.assertTrue(
            consume_graph_policy_retry(self.store, task)
        )

        self.store.finish(
            self.task_id,
            "blocked",
            "invalid_handoff"
        )

    def test_protocol_requires_previous_consumption(self):
        with self.assertRaises(ValueError):
            authorize_graph_policy_retry(
                self.store,
                self.task_id,
                self.digest,
                protocol_probe=self.protocol_probe()
            )

        self.assertEqual(
            self.store.task(self.task_id),
            self.old
        )

    def test_unverified_protocol_probe_rejected(self):
        self.consume_original_grant()

        before = self.store.task(self.task_id)

        probe = self.protocol_probe()
        probe["source_verified"] = False

        with self.assertRaises(ValueError):
            authorize_graph_policy_retry(
                self.store,
                self.task_id,
                self.digest,
                protocol_probe=probe
            )

        self.assertEqual(
            self.store.task(self.task_id),
            before
        )

    def test_protocol_upgrade_grant_is_single_use(self):
        self.consume_original_grant()

        before = self.store.task(self.task_id)

        authorize_graph_policy_retry(
            self.store,
            self.task_id,
            self.digest,
            protocol_probe=self.protocol_probe()
        )

        after = self.store.task(self.task_id)

        for field in ("attempts", "rotations", "stale"):
            self.assertEqual(after[field], before[field])

        self.assertEqual(after["status"], "queued")

        task = self.store.claim()

        self.assertTrue(
            consume_graph_policy_retry(self.store, task)
        )

        self.assertFalse(
            consume_graph_policy_retry(self.store, task)
        )

        self.store.finish(
            self.task_id,
            "blocked",
            "invalid_handoff"
        )

        with self.assertRaises(ValueError):
            authorize_graph_policy_retry(
                self.store,
                self.task_id,
                self.digest,
                protocol_probe=self.protocol_probe()
            )

        self.assertEqual(
            self.store.read(
                "SELECT * FROM api_requests ORDER BY id"
            ),
            self.history
        )

        events = self.store.read(
            "SELECT kind FROM events WHERE task_id=?",
            (self.task_id,)
        )

        kinds = [event["kind"] for event in events]

        self.assertEqual(
            kinds.count("graph_policy_retry_consumed"),
            1
        )

        self.assertEqual(
            kinds.count("graph_protocol_retry_consumed"),
            1
        )


    def v3_probe(self):

        return {
            "version":"readonly-handoff-v3",
            "checkpoint":self.digest,
            "requests":5,
            "source_verified":True,
            "expected_command_verified":True,
            "identical_task_objective":True,
            "identical_workspace":True
        }

    def consume_v2_grant(self):

        self.consume_original_grant()

        authorize_graph_policy_retry(
            self.store,
            self.task_id,
            self.digest,
            protocol_probe=self.protocol_probe()
        )

        self.assertTrue(
            consume_graph_policy_retry(
                self.store,
                self.store.claim()
            )
        )

        self.store.finish(
            self.task_id,
            "blocked",
            "invalid_handoff"
        )

    def test_v3_requires_consumed_v2(self):

        self.consume_original_grant()

        with self.assertRaises(ValueError):
            authorize_graph_policy_retry(
                self.store,
                self.task_id,
                self.digest,
                protocol_probe=self.v3_probe()
            )

    def test_v3_requires_exact_checkpoint(self):

        self.consume_v2_grant()

        probe = self.v3_probe()
        probe["checkpoint"] = "b"*64

        with self.assertRaises(ValueError):
            authorize_graph_policy_retry(
                self.store,
                self.task_id,
                self.digest,
                protocol_probe=probe
            )

    def test_v3_requires_semantic_acceptance(self):

        self.consume_v2_grant()

        for field in (
            "expected_command_verified",
            "identical_task_objective",
            "identical_workspace"
        ):
            probe = self.v3_probe()
            probe[field] = False

            with self.subTest(field=field):
                with self.assertRaises(ValueError):
                    authorize_graph_policy_retry(
                        self.store,
                        self.task_id,
                        self.digest,
                        protocol_probe=probe
                    )

    def test_v3_grant_is_single_use(self):

        self.consume_v2_grant()

        before = self.store.task(self.task_id)

        authorize_graph_policy_retry(
            self.store,
            self.task_id,
            self.digest,
            protocol_probe=self.v3_probe()
        )

        after = self.store.task(self.task_id)

        for field in (
            "attempts","rotations","stale","last_hash"
        ):
            self.assertEqual(
                after[field],before[field]
            )

        task = self.store.claim()

        self.assertTrue(
            consume_graph_policy_retry(
                self.store,task
            )
        )

        self.assertFalse(
            consume_graph_policy_retry(
                self.store,task
            )
        )

        self.store.finish(
            self.task_id,
            "blocked",
            "invalid_handoff"
        )

        with self.assertRaises(ValueError):
            authorize_graph_policy_retry(
                self.store,
                self.task_id,
                self.digest,
                protocol_probe=self.v3_probe()
            )

        self.assertEqual(
            self.store.read(
                "SELECT * FROM api_requests ORDER BY id"
            ),
            self.history
        )

        kinds = [
            row["kind"] for row in self.store.read(
                "SELECT kind FROM events WHERE task_id=?",
                (self.task_id,)
            )
        ]

        for kind in (
            "graph_policy_retry_consumed",
            "graph_protocol_retry_consumed",
            "graph_protocol_v3_retry_consumed"
        ):
            self.assertEqual(kinds.count(kind),1)


    def v4_root(self):

        return self.store.read("""
            SELECT root_task_id FROM task_graph_nodes
            WHERE task_id=?
        """,(self.task_id,))[0]["root_task_id"]

    def authorize_v4(self):

        return authorize_v4_graph_recovery(
            self.store,
            self.project,
            self.v4_root(),
            self.digest
        )

    def test_v4_batch_selects_eligible_readonly_task(self):

        granted = self.authorize_v4()

        self.assertEqual(granted,[self.task_id])

        task = self.store.task(self.task_id)

        self.assertEqual(task["status"],"queued")

        for field in (
            "attempts","rotations","stale","last_hash"
        ):
            self.assertEqual(task[field],self.old[field])

        self.assertEqual(
            self.store.read(
                "SELECT * FROM api_requests ORDER BY id"
            ),
            self.history
        )

    def test_v4_batch_grant_consumed_once(self):

        self.authorize_v4()

        task = self.store.claim()

        self.assertTrue(
            consume_graph_policy_retry(self.store,task)
        )

        self.assertFalse(
            consume_graph_policy_retry(self.store,task)
        )

        self.store.finish(
            self.task_id,
            "blocked",
            "invalid_handoff"
        )

        with self.assertRaises(ValueError):
            self.authorize_v4()

    def test_v4_batch_rejects_wrong_checkpoint(self):

        with self.assertRaises(ValueError):
            authorize_v4_graph_recovery(
                self.store,self.project,
                self.v4_root(),"b"*64
            )

        self.assertEqual(
            self.store.task(self.task_id),
            self.old
        )

    def test_v4_batch_resumes_controller_interruption(self):

        with self.store.tx() as c:
            c.execute("""
                UPDATE tasks
                SET status='paused',
                    reason='controller_stop'
                WHERE id=?
            """,(self.task_id,))

        self.assertEqual(
            self.authorize_v4(),
            [self.task_id]
        )

        self.assertTrue(
            consume_graph_policy_retry(
                self.store,self.store.claim()
            )
        )

    def test_v4_batch_does_not_override_operator_pause(self):

        with self.store.tx() as c:
            c.execute("""
                UPDATE tasks
                SET status='paused',
                    reason='operator_pause'
                WHERE id=?
            """,(self.task_id,))

        with self.assertRaises(ValueError):
            self.authorize_v4()

        self.assertEqual(
            self.store.task(self.task_id)["status"],
            "paused"
        )

    def test_v4_batch_respects_unfinished_children(self):

        with self.store.tx() as c:

            c.execute("""
                UPDATE tasks
                SET status='queued'
                WHERE id=?
            """,(self.task_id,))

        persist_decomposition(
            self.store,
            self.task_id,
            {
                "children":[
                    {
                        "key":"source",
                        "title":"Locate source",
                        "objective":"Find exact recovery source.",
                        "acceptance":"Identify its location.",
                        "depends_on":[]
                    },
                    {
                        "key":"review",
                        "title":"Review source",
                        "objective":"Review identified recovery conditions.",
                        "acceptance":"Report recovery conditions.",
                        "depends_on":["source"]
                    }
                ]
            },
            allowance=1
        )

        with self.store.tx() as c:
            c.execute("""
                UPDATE tasks
                SET status='blocked',
                    reason='invalid_handoff'
                WHERE id=?
            """,(self.task_id,))

        with self.assertRaises(ValueError):
            self.authorize_v4()


if __name__ == "__main__":
    unittest.main()
