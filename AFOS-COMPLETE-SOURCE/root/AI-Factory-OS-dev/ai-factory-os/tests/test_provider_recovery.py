"""Offline fault injection: real SQLite/controller, simulated HTTPS only."""
import http.client
import json
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from ai_factory.config import Config
from ai_factory.controller import Controller, worker_lock
from ai_factory.provider import MockAI, Orimise, ProviderError, error_category
from ai_factory.runner import Result
from ai_factory.store import Store


class FakeResponse:
    def __init__(self, chunks=(), status=200, raw=b""):
        self.status=status
        self.chunks=iter(chunks)
        self.raw=raw

    def getheader(self, *args):
        return "text/event-stream"

    def read(self, n):
        return self.raw[:n]

    def read1(self, n):
        chunk=next(self.chunks, b"")
        if isinstance(chunk, Exception):
            raise chunk
        return chunk


class ProviderRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix="af-provider-")
        self.addCleanup(self.tmp.cleanup)
        self.now=1000000
        self.store=Store(self.tmp.name, lambda: self.now)
        self.cfg=Config(max_attempts=2, max_sessions=3)
        self.project=self.store.project("recovery", "Exercise bounded recovery")
        self.task=self.store.submit(self.project,"fault","test","work",2)
        self.store.claim()
        self.session=self.store.new_session(self.task)
        self.provider=Orimise.__new__(Orimise)
        self.provider.cfg=self.cfg
        self.provider.store=self.store
        self.provider.key="fake-test-credential"
        import tempfile as _credential_tempfile
        from pathlib import Path as _CredentialPath
        from dataclasses import replace as _credential_replace
        _credential_dir = _credential_tempfile.TemporaryDirectory()
        self.addCleanup(_credential_dir.cleanup)
        _credential_path = _CredentialPath(_credential_dir.name) / "fixture.key"
        _credential_path.write_text(self.provider.key, encoding='utf-8')
        _credential_path.chmod(0o600)
        self.provider.cfg = _credential_replace(
            self.provider.cfg, key_file=str(_credential_path)
        )
        self.cfg = self.provider.cfg

    def send(self, response=None, stage=None, failure=None, close_failure=None,
             task=None, session=None):
        def step(name, value=None):
            if stage==name:
                raise failure
            return value
        conn=SimpleNamespace(
            request=lambda *a, **kw: step("request"),
            getresponse=lambda: step("getresponse",response),
            close=lambda: step("close"))
        if close_failure:
            def close():
                raise close_failure
            conn.close=close
        def connect(*a, **kw):
            return step("constructor",conn)
        with patch("ai_factory.provider.http.client.HTTPSConnection",side_effect=connect):
            return self.provider.send(
                {"model":self.cfg.model,"input":"fixture","stream":True},
                self.task if task is None else task,
                self.session if session is None else session)

    def requests(self):
        return self.store.read("SELECT * FROM api_requests ORDER BY id")

    @staticmethod
    def event(value):
        return b"data: "+json.dumps(value).encode()+b"\n\n"

    def test_structured_errors_and_untrusted_messages(self):
        cases=[
            (500,{},"upstream"), (502,{},"upstream"), (503,{},"upstream"),
            (504,{},"upstream"), (401,{},"auth"), (402,{},"quota"),
            (429,{},"rate_limit"), (413,{},"payload"),
            (400,{"code":"CONTEXT_LENGTH_EXCEEDED"},"provider_context"),
            (400,{"response":{"error":{"code":"server_error"}}},"upstream"),
            (400,{"error":{"code":"internal_server_error"}},"upstream"),
            (400,{"error":{"type":"authentication_error"}},"auth"),
            (400,{"error":{"code":"insufficient_quota"}},"quota"),
            (400,{"response":{"incomplete_details":{"reason":"context_window_exceeded"}}},"provider_context"),
            (400,{"message":"server_error context_length_exceeded invalid_api_key"},"provider_request"),
        ]
        for status,body,expected in cases:
            with self.subTest(status=status,body=body):
                self.assertEqual(error_category(status,json.dumps(body).encode()),expected)
        self.assertEqual(error_category(400,b"invalid json"),"provider_request")

    def test_server_error_http_and_sse(self):
        responses=[FakeResponse(status=500), FakeResponse([self.event({
            "type":"response.failed","response":{"error":{"code":"server_error"}}})]),
            FakeResponse([self.event({"type":"error","error":{"code":"internal_server_error"}})])]
        for response in responses:
            with self.subTest(response=response):
                with self.assertRaises(ProviderError) as ctx:
                    self.send(response)
                self.assertEqual(ctx.exception.category,"upstream")
                self.assertEqual(self.requests()[-1]["status"],"upstream")

    def test_timeouts_at_every_network_stage_remain_charged(self):
        for stage in ("constructor","request","getresponse","read"):
            with self.subTest(stage=stage):
                with self.assertRaises(ProviderError) as ctx:
                    self.send(FakeResponse([TimeoutError()]),stage=stage,failure=TimeoutError())
                self.assertEqual(ctx.exception.category,"upstream_timeout")
                self.assertEqual(self.requests()[-1]["status"],"ambiguous")
        self.assertEqual(len(self.requests()),4)

    def test_disconnect_and_truncated_stream_remain_ambiguous(self):
        for response in (FakeResponse(),FakeResponse([ConnectionResetError()]),
                         FakeResponse([b'data: {"type":"response.created"}\n\n'])):
            with self.subTest(response=response):
                with self.assertRaises(ProviderError) as ctx:
                    self.send(response)
                self.assertEqual(ctx.exception.category,"network_or_response")
                self.assertEqual(self.requests()[-1]["status"],"ambiguous")

    def test_close_failure_does_not_mask_success_or_error(self):
        completed=self.event({"type":"response.completed","response":{
            "usage":{"input_tokens":22,"output_tokens":9}}})
        self.assertIsNone(self.send(FakeResponse([completed]),close_failure=OSError()))
        row=self.requests()[-1]
        self.assertEqual((row["status"],row["input_tokens"],row["output_tokens"]),("ok",22,9))
        with self.assertRaises(ProviderError) as ctx:
            self.send(FakeResponse([TimeoutError()]),close_failure=http.client.HTTPException())
        self.assertEqual(ctx.exception.category,"upstream_timeout")
        self.assertEqual(self.requests()[-1]["status"],"ambiguous")

    def test_malformed_completion_is_not_success(self):
        with self.assertRaises(ProviderError) as ctx:
            self.send(FakeResponse([self.event({"type":"response.completed","response":None})]))
        self.assertEqual(ctx.exception.category,"invalid_response")
        self.assertEqual(self.requests()[0]["status"],"invalid_response")

    def test_ambiguous_cap_and_ids_survive_reopen_and_recovery(self):
        from dataclasses import replace
        self.cfg=replace(
            self.cfg,
            max_requests_per_task=2,
        )
        self.provider.cfg=self.cfg
        for response in (FakeResponse([TimeoutError()]),FakeResponse()):
            with self.assertRaises(ProviderError):
                self.send(response)
        before=self.requests()
        reopened=Store(self.tmp.name,lambda:self.now)
        with worker_lock(reopened.root):
            self.assertEqual(reopened.recover(),1)
        self.assertEqual(reopened.read("SELECT * FROM api_requests ORDER BY id"),before)
        self.assertEqual(reopened.task(self.task)["attempts"],1)
        claimed=reopened.claim()
        self.assertEqual(claimed["id"],self.task)
        next_session=reopened.new_session(self.task)
        self.assertNotEqual(next_session,self.session)
        self.provider.store=reopened
        with self.assertRaises(ProviderError) as ctx:
            self.send(FakeResponse(),session=next_session)
        self.assertEqual(ctx.exception.category,"task_request_limit")
        self.assertEqual(len(self.requests()),2)

    def test_controller_retries_then_blocks_without_resetting_history(self):
        # Each case has a separate durable store, never a reset of an existing cap.
        faults=(lambda:FakeResponse(status=500),
                lambda:FakeResponse([self.event({"type":"response.failed","response":{
                    "error":{"code":"server_error"}}})]),
                lambda:FakeResponse([TimeoutError()]),lambda:FakeResponse())
        for index,response in enumerate(faults):
            with self.subTest(fault=index), tempfile.TemporaryDirectory(prefix="af-retry-") as root:
                store=Store(root,lambda:self.now)
                project=store.project("retry","Bounded retries")
                task=store.submit(project,"fault","test","work",2)
                self.provider.store=store
                calls=[]
                def execute(task,session,workspace,prompt):
                    calls.append((task["id"],session,task["attempts"]))
                    try:
                        self.send(response(),task=task["id"],session=session)
                    except ProviderError as exc:
                        return Result(exc.category)
                    self.fail("fault must fail")
                runner=SimpleNamespace(execute=execute,verify=lambda *a:(True,"fixture"))
                controller=Controller(self.cfg,store,MockAI(),runner)
                self.assertEqual(controller.tick(),"executed")
                self.assertEqual(store.task(task)["status"],"queued")
                self.assertEqual(controller.tick(),"api_wait")
                self.assertEqual(len(calls),1)
                self.now+=121
                # Recreate controller to exercise persisted backoff and task history.
                controller=Controller(self.cfg,store,MockAI(),runner)
                self.assertEqual(controller.tick(),"executed")
                self.assertEqual((store.task(task)["status"],store.task(task)["attempts"]),("blocked",2))
                self.assertEqual(store.setting("api_failures"),"2")
                self.assertEqual([c[0] for c in calls],[task,task])
                self.assertEqual([c[2] for c in calls],[1,2])
                self.assertEqual(len({c[1] for c in calls}),2)
                self.assertEqual(len(store.read("SELECT * FROM api_requests")),2)
                self.assertEqual(controller.tick(),"api_wait")
                self.assertEqual(len(calls),2)

    def test_auth_and_quota_require_owner_instead_of_retry(self):
        for status,reason in ((401,"auth"),(402,"quota")):
            with self.subTest(status=status), tempfile.TemporaryDirectory(prefix="af-owner-") as root:
                store=Store(root,lambda:self.now)
                project=store.project("owner","Owner gate")
                task=store.submit(project,"fault","test","work",2)
                self.provider.store=store
                def execute(task,session,workspace,prompt):
                    try:
                        self.send(FakeResponse(status=status),task=task["id"],session=session)
                    except ProviderError as exc:
                        return Result(exc.category)
                    self.fail("fault must fail")
                controller=Controller(self.cfg,store,MockAI(),SimpleNamespace(
                    execute=execute,verify=lambda *a:(True,"fixture")))
                self.assertEqual(controller.tick(),"executed")
                self.assertEqual(store.task(task)["status"],"blocked")
                self.assertEqual(store.setting("api_reason"),reason)
                self.now+=2*31536000
                self.assertEqual(controller.tick(),"api_wait")
                self.assertEqual(len(store.read("SELECT * FROM api_requests")),1)


if __name__=="__main__":
    unittest.main()
