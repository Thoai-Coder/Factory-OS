import argparse
import json
import os
import sqlite3
from pathlib import Path
from .config import Config
from .controller import Controller, worker_lock
from .provider import MockAI, Orimise
from .runner import MockRunner,CodexRunner
from .store import Store
from .workspace import Workspace
from .research import validate_url
from .telegram import Telegram
from .operations import backup as full_backup, verify, restore_copy, prune_backups
from .diagnostics import doctor, health

def cli_parser():
    p=argparse.ArgumentParser(prog="ai-factory")
    p.add_argument("--state",type=Path,default=Path.home()/".local/state/ai-factory-os")
    p.add_argument("--config",type=Path)
    sub=p.add_subparsers(dest="cmd",required=True)
    sub.add_parser("init")
    sub.add_parser("doctor")
    sub.add_parser("health")
    sub.add_parser("background")
    sub.add_parser("telegram-service")
    project=sub.add_parser("project")
    project.add_argument("name")
    project.add_argument("--goal",required=True)
    project.add_argument("--source",type=Path)
    source=sub.add_parser("source")
    source.add_argument("project",type=int)
    source.add_argument("url")
    task=sub.add_parser("submit")
    task.add_argument("project",type=int)
    task.add_argument("--title",required=True)
    task.add_argument("--objective",required=True)
    task.add_argument("--kind",choices=("work","research"),default="work")
    run=sub.add_parser("run")
    run.add_argument("--once",action="store_true")
    status=sub.add_parser("status")
    status.add_argument("id",nargs="?",type=int)
    logs=sub.add_parser("logs")
    logs.add_argument("id",nargs="?",type=int)
    logs.add_argument("--limit",type=int,default=20)
    for command in ("pause","resume","cancel"):
        s=sub.add_parser(command)
        s.add_argument("id",nargs="?" if command!="cancel" else None,type=int)
    sub.add_parser("stopall")
    retry=sub.add_parser("retry")
    retry.add_argument("id",type=int)
    sub.add_parser("clear-api-gate")
    backup=sub.add_parser("backup")
    backup.add_argument("destination",type=Path)
    backup.add_argument("--retain",type=int,
                        help="giữ lại N snapshot đã verify trong thư mục đích")
    vb=sub.add_parser("verify-backup")
    vb.add_argument("destination",type=Path)
    restore=sub.add_parser("restore-copy")
    restore.add_argument("snapshot",type=Path)
    restore.add_argument("destination",type=Path)
    return p

def main(argv=None):
    args=cli_parser().parse_args(argv)
    os.umask(0o077)
    try:
        if args.cmd == "telegram-service" and os.geteuid() == 0:
            raise ValueError("root_execution_denied")
        cfg=Config.load(args.config)
        store=Store(args.state)
        work=Workspace(store.root)
        cmd=args.cmd
        if cmd in ("init","run","project","submit"):
            with store.tx() as c:
                mode=store.value(c,"mode")
                if mode and mode!=cfg.mode: raise ValueError("separate_mock_and_live_state_required")
                store.put(c,"mode",cfg.mode)
        if cmd in ("doctor","health"):
            result=doctor(cfg,store) if cmd=="doctor" else health(cfg,store)
            print(json.dumps(result,ensure_ascii=False,indent=2))
            return 0 if (result["ready_for_bounded_live_probe"] if cmd=="doctor" else result["healthy"]) else 1
        elif cmd=="init":
            print("AI-Factory OS state initialized")
        elif cmd=="project":
            with worker_lock(store.root):
                id=store.project(args.name,args.goal)
                try:
                    if args.source: work.import_source(id,args.source)
                    else: work.path(id)
                    work.checkpoint(id)
                except BaseException:
                    with store.tx() as c: c.execute("DELETE FROM projects WHERE id=?",(id,))
                    raise
                print(id)
        elif cmd=="source":
            validate_url(args.url)
            with store.tx() as c: c.execute("INSERT INTO sources(project_id,url) VALUES(?,?)",(args.project,args.url))
            print("source added; content will be treated as untrusted")
        elif cmd=="submit":
            print(store.submit(args.project,args.title,args.objective,args.kind,cfg.max_attempts))
        elif cmd=="telegram-service":
            if os.geteuid()==0:
                raise ValueError("root_execution_denied")
            if not cfg.telegram_independent:
                raise ValueError("independent_telegram_required")

            import signal
            from .telegram_service import TelegramService

            service = TelegramService(
                store,
                Telegram(cfg,store),
                cfg.max_requests_per_day,
            )

            def stop_telegram(sig,frame):
                service.stop()

            previous = {}
            try:
                for sig in (signal.SIGTERM,signal.SIGINT):
                    previous[sig] = signal.signal(
                        sig,stop_telegram
                    )
                service.run(store.root)
            finally:
                for sig,handler in previous.items():
                    signal.signal(sig,handler)

        elif cmd=="run":
            if cfg.mode in ("orimise","xpiki","nghimmo"):
                if os.geteuid()==0: raise ValueError("do_not_run_live_as_root")
                planner=Orimise(cfg,store); runner=CodexRunner(cfg,store,planner)
                # Fail closed before scheduling any live API request.
                import tempfile
                with tempfile.TemporaryDirectory(dir=store.root,prefix=".probe-") as preflight:
                    runner.preflight(Path(preflight))
            else: planner=MockAI();runner=MockRunner()
            notifier = (
                Telegram(cfg,store)
                if cfg.telegram_token_file
                and not cfg.telegram_independent
                else None
            )
            Controller(cfg,store,planner,runner,notifier=notifier).run(once=args.once)
        elif cmd=="background":
            from .supervisor import background
            print(json.dumps(background(cfg,store,args.config),ensure_ascii=False))
        elif cmd=="status":
            if args.id:
                t=store.task(args.id)
                if not t: raise ValueError("task_missing")
                result={k:v for k,v in t.items() if k not in ("objective","fingerprint")}
                result["sessions"]=store.read("SELECT id,attempt,started,ended,reason,digest FROM sessions WHERE task_id=? ORDER BY started DESC LIMIT 10",(args.id,))
            else:
                result={"projects":store.read("SELECT id,name,active,next_research FROM projects ORDER BY id"),
                        "tasks":store.read("SELECT id,project_id,title,status,attempts,allowance,rotations,repairs,reason FROM tasks ORDER BY id DESC LIMIT 30"),
                        "paused":store.setting("paused")=="1","heartbeat":store.setting("heartbeat"),
                        "api_until":store.setting("api_until","0"),"api_reason":store.setting("api_reason"),
                        "requests":store.read("SELECT status,count(*) AS count,SUM(input_tokens) AS input_tokens,SUM(output_tokens) AS output_tokens FROM api_requests GROUP BY status")}
            print(json.dumps(result,ensure_ascii=False,indent=2))
        elif cmd=="logs":
            n=max(1,min(args.limit,100))
            if args.id:
                result=store.read("SELECT * FROM events WHERE task_id=? ORDER BY id DESC LIMIT ?",(args.id,n))
            else: result=store.read("SELECT * FROM events ORDER BY id DESC LIMIT ?",(n,))
            print(json.dumps(result,ensure_ascii=False,indent=2))
        elif cmd in ("pause","resume","cancel","stopall"):
            store.control(cmd,getattr(args,"id",None));print("OK")
        elif cmd=="retry":
            # Operator-authorized single additional attempt; history stays intact.
            with store.tx() as c:
                t=c.execute("SELECT * FROM tasks WHERE id=?",(args.id,)).fetchone()
                if not t or t["status"] not in ("blocked","failed","paused") or t["desired"]:
                    raise ValueError("retry_requires_terminal_or_paused")
                if t["parent"]: raise ValueError("repair_retry_not_supported")
                if c.execute("SELECT 1 FROM tasks WHERE parent=? AND status IN ('queued','running','paused','api_wait')",(args.id,)).fetchone():
                    raise ValueError("active_repair")
                c.execute("UPDATE tasks SET status='queued',allowance=MAX(allowance,attempts+1),available=?,reason='operator_retry' WHERE id=?",
                          (store.clock(),args.id))
                store.event(c,args.id,"operator_retry","one explicit extra attempt")
            print("OK")
        elif cmd=="clear-api-gate":
            with store.tx() as c:
                store.put(c,"api_until",0);store.put(c,"api_reason","");store.put(c,"api_failures",0)
                store.event(c,None,"api_gate_cleared","operator")
            print("OK")
        elif cmd=="backup":
            with worker_lock(store.root):
                full_backup(store,work,args.destination)
                if args.retain is not None:
                    prune_backups(args.destination.parent, args.retain)
            print("Full state backup verified; credentials excluded")
        elif cmd=="verify-backup":
            verify(args.destination)
            print("Backup verified")
        elif cmd=="restore-copy":
            restore_copy(args.snapshot,args.destination)
            print("Restored into a new directory; existing state unchanged")
        return 0
    except (ValueError,OSError,sqlite3.Error) as exc:
        # Never print arbitrary paths, HTTP bodies, credential material, or tracebacks.
        print("ERROR:",type(exc).__name__,str(exc) if isinstance(exc,ValueError) and str(exc).replace("_","").isalnum() and len(str(exc))<=100 else "inspect configuration and local status")
        return 1
