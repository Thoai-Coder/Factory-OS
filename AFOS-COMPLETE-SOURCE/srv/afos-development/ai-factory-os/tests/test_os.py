import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import patch
import sys
import socket
import http.client
from types import SimpleNamespace

from ai_factory.config import Config, read_secret
from ai_factory.controller import Controller, worker_lock
from ai_factory.store import Store
from ai_factory.runner import MockRunner, Result, bounded_process, sandbox_args
from ai_factory.provider import MockAI, Orimise, ProviderError, error_category
from ai_factory.workspace import Workspace
from ai_factory.research import validate_url, fetch, collect
from ai_factory.telegram import Telegram
from ai_factory.gateway import serve

class Clock:
    def __init__(self): self.now=1000000
    def __call__(self): return self.now

class ScriptedRunner:
    def __init__(self,results): self.results=iter(results);self.calls=0
    def execute(self,task,session,workspace,prompt):
        self.calls+=1
        result,change=next(self.results)
        if change:(workspace/f"step-{self.calls}.txt").write_text(str(self.calls))
        return result
    def verify(self,task,workspace): return True,"fixture_gate"

class OSCase(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix="af-")
        self.addCleanup(self.tmp.cleanup)
        self.clock=Clock()
        self.store=Store(self.tmp.name,self.clock)
        self.cfg=Config(research_interval_seconds=100,max_sessions=8)
        self.project=self.store.project("demo","Build a safe example")
        self.work=Workspace(self.store.root)

    def task(self,goal="test",kind="work"):
        return self.store.submit(self.project,"task",goal,kind,self.cfg.max_attempts)

    def controller(self,runner=None,planner=None):
        return Controller(self.cfg,self.store,planner or MockAI(),runner or MockRunner())

    def test_empty_queue_creates_and_completes_own_work(self):
        c=self.controller()
        self.assertEqual(c.tick(),"discovery")
        self.assertEqual(c.tick(),"executed")
        t=self.store.task(1)
        self.assertEqual(t["status"],"succeeded")
        self.assertEqual(t["reason"],"mock_fixture_unittest_passed=1")
        self.assertEqual(c.tick(),"idle")
        self.assertTrue(self.store.read("SELECT * FROM memories"))
        self.assertTrue((self.work.path(self.project)/"calculator.py").exists())

    def test_research_schedule_and_dedup(self):
        c=self.controller()
        c.tick();c.tick();self.clock.now+=101;c.tick()
        self.assertEqual(len(self.store.read("SELECT * FROM tasks")),1)
        self.assertTrue(self.store.read("SELECT * FROM events WHERE kind='discovery_duplicate'"))

    def test_no_useful_idea_no_work(self):
        c=self.controller(planner=SimpleNamespace(decide=lambda prompt:{"action":"none"}))
        self.assertEqual(c.tick(),"discovery")
        self.assertFalse(self.store.read("SELECT * FROM tasks"))

    def test_invalid_plan_rejected(self):
        c=self.controller(planner=SimpleNamespace(decide=lambda p: {"action":"task","title":"x","objective":9}))
        self.assertEqual(c.tick(),"idle")
        self.assertFalse(self.store.read("SELECT * FROM tasks"))

    def test_five_sessions_one_attempt(self):
        id=self.task()
        r=ScriptedRunner([(Result("context_rotate"),True)]*4+[(Result("ok","done"),True)])
        self.controller(r).tick()
        t=self.store.task(id)
        self.assertEqual((t["status"],t["attempts"],t["rotations"]),("succeeded",1,5))
        sessions=self.store.read("SELECT * FROM sessions")
        self.assertEqual(len({x["id"] for x in sessions}),5)
        self.assertEqual(len({x["attempt"] for x in sessions}),1)
        self.assertEqual(len(self.store.read("SELECT * FROM checkpoints")),5)

    def test_two_stale_sessions_block(self):
        id=self.task()
        r=ScriptedRunner([(Result("context_rotate"),False)]*2)
        self.controller(r).tick()
        self.assertEqual(self.store.task(id)["reason"],"stagnant")
        self.assertEqual(r.calls,2)
        self.assertEqual(self.store.task(id)["attempts"],1)

    def test_automatic_repair_and_same_task(self):
        id=self.task()
        runner=ScriptedRunner([(Result("context_rotate"),False)]*2+
                              [(Result("ok","done"),True),(Result("ok","done"),True)])
        c=self.controller(runner)
        c.tick()
        self.assertEqual(self.store.task(id)["status"],"blocked")
        c.tick()
        self.assertEqual(self.store.task(id)["status"],"queued")
        self.assertEqual(self.store.task(id)["attempts"],1)
        c.tick()
        self.assertEqual(self.store.task(id)["status"],"succeeded")
        self.assertEqual(self.store.task(id)["attempts"],2)
        repairs=self.store.read("SELECT * FROM tasks WHERE parent=?",(id,))
        self.assertEqual(len(repairs),1)
        self.assertEqual(repairs[0]["status"],"succeeded")

    def test_failed_repair_does_not_recurse(self):
        id=self.task()
        r=ScriptedRunner([(Result("context_rotate"),False)]*4)
        c=self.controller(r)
        c.tick();c.tick()
        self.assertEqual(self.store.task(id)["reason"],"repair_unsuccessful")
        self.assertFalse(c.repair())
        self.assertEqual(len(self.store.read("SELECT * FROM tasks")),2)

    def test_session_cap(self):
        id=self.task()
        r=ScriptedRunner([(Result("context_rotate"),True)]*8)
        self.controller(r).tick()
        self.assertEqual(self.store.task(id)["reason"],"session_limit")

    def test_crash_recovery_keeps_id_and_attempt(self):
        id=self.task()
        t=self.store.claim();s=self.store.new_session(id)
        self.assertEqual(t["attempts"],1)
        fresh=Store(self.tmp.name,self.clock)
        self.assertEqual(fresh.recover(),1)
        self.assertEqual(fresh.task(id)["status"],"queued")
        self.assertEqual(fresh.read("SELECT reason FROM sessions WHERE id=?",(s,))[0]["reason"],"controller_crash")
        self.assertEqual(fresh.claim()["id"],id)
        self.assertEqual(fresh.task(id)["attempts"],2)

    def test_exclusive_controller(self):
        with worker_lock(self.store.root):
            with self.assertRaises(BlockingIOError):
                with worker_lock(self.store.root): pass

    def test_single_running(self):
        self.task("first");self.task("second")
        self.assertIsNotNone(self.store.claim())
        self.assertIsNone(self.store.claim())

    def test_pause_and_resume(self):
        id=self.task()
        self.store.control("pause")
        self.assertEqual(self.controller().tick(),"paused")
        self.assertEqual(self.store.task(id)["attempts"],0)
        self.store.control("resume")
        self.store.control("pause",id)
        self.assertIsNone(self.store.claim())
        self.store.control("resume",id)
        self.assertEqual(self.store.claim()["id"],id)

    def test_stopall_wins(self):
        id=self.task()
        self.store.claim()
        s=self.store.new_session(id)
        self.store.control("stopall")
        self.assertFalse(self.store.may_continue(id))
        self.store.session_end(id,s,"ok","hash","test")
        self.assertEqual(self.store.finish(id,"succeeded","test"),"cancelled")
        self.assertEqual(self.controller().tick(),"paused")

    def test_pause_during_session(self):
        id=self.task()
        store=self.store
        class Runner(ScriptedRunner):
            def execute(self,task,session,workspace,prompt):
                store.control("pause",id)
                return Result("ok","done")
        c=self.controller(Runner([]))
        c.tick()
        self.assertEqual(self.store.task(id)["status"],"paused")

    def test_api_auth_gate(self):
        id=self.task()
        r=ScriptedRunner([(Result("auth"),False)])
        c=self.controller(r);c.tick()
        self.assertEqual(self.store.task(id)["status"],"blocked")
        self.assertEqual(self.store.setting("api_reason"),"auth")
        self.assertEqual(c.tick(),"api_wait")

    def test_upstream_retry_backoff(self):
        id=self.task()
        r=ScriptedRunner([(Result("upstream"),False),(Result("ok","done"),True)])
        c=self.controller(r);c.tick()
        self.assertEqual(self.store.task(id)["status"],"queued")
        self.assertEqual(c.tick(),"api_wait")
        self.clock.now+=121
        c.tick()
        self.assertEqual(self.store.task(id)["status"],"succeeded")
        self.assertEqual(self.store.task(id)["attempts"],2)

    def test_request_budget_not_reset_by_context(self):
        id=self.task();self.store.claim();s=self.store.new_session(id)
        cfg=replace(self.cfg,max_requests_per_task=2)
        x=self.store.reserve(cfg,id,s,"codex",100);self.store.complete_request(x,"ok",{"input_tokens":5,"output_tokens":2})
        self.store.session_end(id,s,"context_rotate","a","")
        s2=self.store.new_session(id)
        self.store.reserve(cfg,id,s2,"codex",100)
        with self.assertRaisesRegex(ValueError,"task_request_limit"):
            self.store.reserve(cfg,id,s2,"codex",100)
        self.assertEqual(len(self.store.read("SELECT * FROM api_requests")),2)

    def test_session_not_replayed(self):
        id=self.task();self.store.claim();s=self.store.new_session(id)
        self.store.session_end(id,s,"ok","x","")
        with self.assertRaisesRegex(ValueError,"session_already_closed"):
            self.store.session_end(id,s,"ok","x","")
        with self.assertRaisesRegex(ValueError,"session_closed"):
            self.store.reserve(self.cfg,id,s,"codex",1)

    def test_daily_cap(self):
        cfg=replace(self.cfg,max_requests_per_day=1)
        self.store.reserve(cfg,None,None,"planner",10)
        with self.assertRaisesRegex(ValueError,"daily_request_limit"):
            self.store.reserve(cfg,None,None,"planner",10)
        self.clock.now+=86400
        self.store.reserve(cfg,None,None,"planner",10)

    def test_duplicate_task(self):
        self.task("same")
        with self.assertRaises(sqlite3.IntegrityError):self.task("same")

    def test_checkpoint_content_reused(self):
        p=self.work.path(self.project);(p/"x.txt").write_text("first")
        a=self.work.checkpoint(self.project)
        self.assertEqual(a,self.work.checkpoint(self.project))
        (p/"x.txt").write_text("second")
        b=self.work.checkpoint(self.project)
        self.assertNotEqual(a,b)
        self.assertEqual((self.work.snapshots/a/"x.txt").read_text(),"first")

    def test_unsafe_workspace_rejected(self):
        p=self.work.path(self.project)
        (p/"bad").symlink_to("/etc/passwd")
        with self.assertRaises(ValueError):self.work.checkpoint(self.project)

    def test_import_ignores_credential(self):
        src=Path(self.tmp.name)/"owner-source"
        src.mkdir();(src/"readme.md").write_text("project");(src/"credential.json").write_text("not a real secret")
        self.work.import_source(self.project,src)
        dst=self.work.path(self.project)
        self.assertTrue((dst/"readme.md").is_file())
        self.assertFalse((dst/"credential.json").exists())

    def test_existing_test_change_rejected(self):
        id=self.task()
        p=self.work.path(self.project);(p/"tests").mkdir()
        (p/"tests"/"test_old.py").write_text("old tests")
        class BadRunner(ScriptedRunner):
            def execute(self,task,session,workspace,prompt):
                (workspace/"tests"/"test_old.py").write_text("removed tests")
                return Result("ok","done")
        self.controller(BadRunner([])).tick()
        self.assertEqual(self.store.task(id)["status"],"blocked")
        self.assertTrue(self.store.read("SELECT * FROM checkpoints WHERE evidence='existing_tests_changed'"))

    def test_multiple_projects_are_separate(self):
        id1=self.task();other=self.store.project("other","goal")
        id2=self.store.submit(other,"other","other","work",3)
        c=self.controller()
        c.tick();c.tick()
        self.assertEqual(self.store.task(id1)["status"],"succeeded")
        self.assertEqual(self.store.task(id2)["status"],"succeeded")
        self.assertNotEqual(self.work.path(self.project),self.work.path(other))

    def test_research_sources_recorded(self):
        with self.store.tx() as c:c.execute("INSERT INTO sources(project_id,url) VALUES(?,?)",(self.project,"https://example.org/a"))
        result=collect(self.store,self.project,lambda url:"public source text")
        self.assertEqual(len(result),1)
        self.assertEqual(len(self.store.read("SELECT * FROM research_notes")),1)

    def test_ssrf_rejected_before_connection(self):
        for url in ("http://example.org","file:///etc/passwd","https://x:y@example.org","https://example.org:8443"):
            with self.assertRaises(ValueError):validate_url(url)
        with patch("ai_factory.research.socket.getaddrinfo",return_value=[(0,0,0,"",("127.0.0.1",443))]):
            with self.assertRaisesRegex(ValueError,"nonpublic_address"):fetch("https://example.org")

    def test_telegram_owner_only_and_replay(self):
        id=self.task()
        tg=Telegram.__new__(Telegram);tg.cfg=replace(self.cfg,owner_id=99,telegram_token_file="dummy");tg.store=self.store
        def msg(uid,update,text):
            return {"update_id":update,"message":{"from":{"id":uid},"chat":{"id":uid,"type":"private"},"text":text}}
        tg._consume(msg(98,1,"/stopall"))
        self.assertEqual(self.store.task(id)["status"],"queued")
        tg._consume(msg(99,2,"/pause"))
        self.assertEqual(self.store.setting("paused"),"1")
        tg._consume(msg(99,3,"/resume"))
        tg._consume(msg(99,2,"/pause"))
        self.assertEqual(self.store.setting("paused"),"0")

    def test_telegram_outbox(self):
        tg=Telegram.__new__(Telegram);tg.cfg=self.cfg;tg.store=self.store;sent=[]
        tg._send=lambda text: sent.append(text) or True
        self.controller().tick();self.controller().tick()
        tg.flush();tg.flush()
        self.assertEqual(len(sent),1)
        self.assertIn("succeeded",sent[0])

    def test_secret_file_permission(self):
        key=Path(self.tmp.name)/"secret.key"
        key.write_text("fake-key")
        key.chmod(0o644)
        with self.assertRaises(ValueError):read_secret(key)
        key.chmod(0o600)
        self.assertEqual(read_secret(key),"fake-key")

    def test_mock_and_live_config_separation(self):
        with self.assertRaises(ValueError):Config(engine="codex")

    def test_proxy_context_and_tool_denied(self):
        p=Orimise.__new__(Orimise);p.cfg=self.cfg
        self.assertTrue(p._validate({"model":self.cfg.model,"input":"hi"}))
        with self.assertRaisesRegex(ProviderError,"context_rotate"):
            p._validate({"model":self.cfg.model,"input":"x"*190000})
        with self.assertRaisesRegex(ProviderError,"remote_tool_denied"):
            p._validate({"model":self.cfg.model,"tools":[{"type":"web_search"}]})
        with self.assertRaisesRegex(ProviderError,"remote_state_denied"):
            p._validate({"model":self.cfg.model,"previous_response_id":"secret"})
        self.assertEqual(error_category(400,b'{"code":"CONTEXT_LENGTH_EXCEEDED"}'),"provider_context")

    def test_bounded_process(self):
        rc,out,why=bounded_process([sys.executable,"-c","print('x'*100000)"],timeout=3,cancel=lambda:False,limit=100)
        self.assertEqual(rc,0);self.assertEqual(len(out),100);self.assertEqual(why,"")
        rc,out,why=bounded_process([sys.executable,"-c","import time;time.sleep(9)"],timeout=.15,cancel=lambda:False)
        self.assertEqual(why,"timeout")
        self.assertNotEqual(rc,0)

    def test_gateway_no_arbitrary_paths(self):
        try:
            probe=socket.socket(socket.AF_UNIX)
            probe.close()
        except PermissionError:
            self.skipTest("AF_UNIX socket creation prohibited by this environment")
        class Fake:
            cfg=self.cfg
            store=self.store
            def send(self,payload,*args,on_chunk=None):
                on_chunk(None,"text/event-stream",200);on_chunk(b"data: DONE\n\n",None,None)
        class Conn(http.client.HTTPConnection):
            def __init__(self,path):super().__init__("localhost");self.path=path
            def connect(self):
                self.sock=socket.socket(socket.AF_UNIX);self.sock.connect(str(self.path))
        with serve(self.store.root,Fake(),1,"fake") as (directory,server):
            conn=Conn(directory/"gateway.sock");conn.request("POST","/other",body=b"{}")
            self.assertEqual(conn.getresponse().status,404);conn.close()
            conn=Conn(directory/"gateway.sock");conn.request("POST","/v1/responses",body=b"{}")
            resp=conn.getresponse();self.assertEqual(resp.status,200);self.assertEqual(resp.read(),b"data: DONE\n\n");conn.close()

    def test_gateway_route_logic_without_socket(self):
        import io
        from ai_factory.gateway import Handler
        h=Handler.__new__(Handler)
        responses=[]
        h.path="/other";h.send_json=lambda status,body:responses.append((status,body))
        h.do_POST()
        self.assertEqual(responses[0][0],404)
        h.path="/v1/responses";h.headers={"Content-Length":"999999"};h.server=SimpleNamespace(provider=SimpleNamespace(cfg=self.cfg),failure="")
        h.do_POST()
        self.assertEqual(responses[-1][0],413);self.assertEqual(h.server.failure,"payload")

    def test_protected_tests_survive_repair_boundary(self):
        id=self.task()
        p=self.work.path(self.project);(p/"tests").mkdir()
        (p/"tests"/"test_old.py").write_text("immutable original")
        class Bad(ScriptedRunner):
            def execute(self,task,session,workspace,prompt):
                (workspace/"tests"/"test_old.py").write_text("weakened")
                return Result("ok","done")
        c=self.controller(Bad([]))
        c.tick();c.tick()
        self.assertEqual(self.store.task(id)["reason"],"repair_unsuccessful")
        self.assertEqual(len(self.store.read("SELECT * FROM protected_tests")),1)

    def test_local_provider_stream_and_usage_with_fake_http(self):
        id=self.task();self.store.claim();s=self.store.new_session(id)
        p=Orimise.__new__(Orimise);p.cfg=self.cfg;p.store=self.store;p.key="fake"
        import tempfile as _credential_tempfile
        from pathlib import Path as _CredentialPath
        from dataclasses import replace as _credential_replace
        _credential_dir = _credential_tempfile.TemporaryDirectory()
        self.addCleanup(_credential_dir.cleanup)
        _credential_path = _CredentialPath(_credential_dir.name) / "fixture.key"
        _credential_path.write_text(p.key, encoding='utf-8')
        _credential_path.chmod(0o600)
        p.cfg = _credential_replace(
            p.cfg, key_file=str(_credential_path)
        )
        class Response:
            status=200
            chunks=iter([b'data: {"type":"response.completed","response":{"usage":{"input_tokens":22,"output_tokens":9}}}\n\n',b""])
            def getheader(self,*args):return "text/event-stream"
            def read1(self,n):return next(self.chunks)
        conn=SimpleNamespace(request=lambda *a,**kw:None,getresponse=lambda:Response(),close=lambda:None)
        with patch("ai_factory.provider.http.client.HTTPSConnection",return_value=conn):
            p.send({"model":self.cfg.model,"input":"hi","stream":True},id,s)
        row=self.store.read("SELECT status,input_tokens,output_tokens FROM api_requests")[0]
        self.assertEqual(row,{"status":"ok","input_tokens":22,"output_tokens":9})
        with self.assertRaisesRegex(ProviderError,"context_rotate"):
            p.send({"model":self.cfg.model,"input":"x"*190000},id,s)
        self.assertEqual(len(self.store.read("SELECT * FROM api_requests")),1)

    def test_full_backup_and_restore_copy(self):
        from ai_factory.operations import backup, verify, restore_copy
        self.controller().tick();self.controller().tick()
        dest=Path(self.tmp.name)/"backup"
        backup(self.store,self.work,dest)
        self.assertTrue(verify(dest))
        restored=Path(self.tmp.name)/"restored"
        restore_copy(dest,restored)
        other=Store(restored,self.clock)
        self.assertEqual(other.task(1)["status"],"succeeded")
        self.assertEqual((restored/"projects"/str(self.project)/"calculator.py").read_text(),
                         (self.work.path(self.project)/"calculator.py").read_text())
        with (dest/"state.sqlite3").open("ab") as f:f.write(b"tamper")
        with self.assertRaisesRegex(ValueError,"backup_hash_mismatch"):verify(dest)

    def test_daily_maintenance_backup(self):
        self.cfg=replace(self.cfg,auto_backup=True,backup_interval_seconds=20)
        c=self.controller()
        for _ in range(3):
            c.tick();self.clock.now+=21
        copies=list((self.store.root/"backups").glob("auto-*"))
        self.assertEqual(len(copies),2)
        from ai_factory.operations import verify
        self.assertTrue(all(verify(x) for x in copies))

    def test_low_disk_blocks_work(self):
        id=self.task()
        with patch("ai_factory.controller.shutil.disk_usage",return_value=SimpleNamespace(free=1)):
            self.assertEqual(self.controller().tick(),"disk_wait")
        self.assertEqual(self.store.task(id)["attempts"],0)

    def test_context_rotation_reduces_handoff(self):
        id=self.task();p=self.work.path(self.project)
        (p/"NEXT_TASK.md").write_text("a"*7000)
        c=self.controller()
        pr=self.store.read("SELECT * FROM projects WHERE id=?",(self.project,))[0]
        task=self.store.task(id)
        normal=c._prompt(task,pr,p,"ok")
        rotated=c._prompt(task,pr,p,"context_rotate")
        self.assertLess(len(rotated),len(normal))
        self.assertIn(task["objective"],rotated)

    def test_real_subprocess_runs_after_launcher_exits(self):
        import subprocess, time, signal
        # Launch a controller in a separate session from a short-lived launcher.
        # This verifies process/SQLite independence locally, not an actual SSH disconnect.
        self.task()
        conf=Path(self.tmp.name)/"demo.toml"
        conf.write_text("[controller]\ntick_seconds=1\n")
        argv=[sys.executable,"-m","ai_factory","--state",self.tmp.name,"--config",str(conf),"run"]
        marker=Path(self.tmp.name)/"pid"
        launch_code="import subprocess,sys,pathlib; p=subprocess.Popen(sys.argv[2:],start_new_session=True,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL); pathlib.Path(sys.argv[1]).write_text(str(p.pid))"
        env = dict(
            os.environ,
            HOME=self.tmp.name,
            PYTHONPATH=str(
                Path(__file__).resolve().parents[1] / "src"
            ),
            PYTHONDONTWRITEBYTECODE="1"
        )
        subprocess.run(
            [sys.executable, "-c", launch_code, str(marker), *argv],
            check=True, timeout=5, env=env
        )
        pid=int(marker.read_text())
        try:
            end=time.monotonic()+6
            while time.monotonic()<end and self.store.task(1)["status"]!="succeeded":time.sleep(.1)
            self.assertEqual(self.store.task(1)["status"],"succeeded")
        finally:
            try:os.kill(pid,signal.SIGTERM)
            except ProcessLookupError:pass
            # Wait for lock release before temporary state is removed.
            end=time.monotonic()+5
            while time.monotonic()<end:
                try:
                    with worker_lock(self.store.root):break
                except BlockingIOError:time.sleep(.1)

if __name__=="__main__":unittest.main()
