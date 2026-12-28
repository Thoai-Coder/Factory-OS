from __future__ import annotations
from contextlib import contextmanager
from pathlib import Path
import json
import os
import sqlite3
import time
import uuid

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects(id INTEGER PRIMARY KEY,name TEXT UNIQUE NOT NULL,
 goal TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, next_research REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY,project_id INTEGER NOT NULL REFERENCES projects,
 title TEXT NOT NULL, objective TEXT NOT NULL, kind TEXT NOT NULL,
 fingerprint TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued',
 desired TEXT NOT NULL DEFAULT '', attempts INTEGER NOT NULL DEFAULT 0,
 allowance INTEGER NOT NULL, rotations INTEGER NOT NULL DEFAULT 0,
 repairs INTEGER NOT NULL DEFAULT 0, stale INTEGER NOT NULL DEFAULT 0,
 created REAL NOT NULL, available REAL NOT NULL, started REAL, parent INTEGER REFERENCES tasks,
 last_hash TEXT NOT NULL DEFAULT '', reason TEXT NOT NULL DEFAULT '',
 CHECK(status IN ('queued','running','paused','failed','blocked','succeeded','cancelled','waiting_repair','waiting_approval','api_wait')),
 CHECK(kind IN ('work','research','repair')));
CREATE UNIQUE INDEX IF NOT EXISTS one_running ON tasks(status) WHERE status='running';
CREATE UNIQUE INDEX IF NOT EXISTS no_duplicate_active ON tasks(project_id,fingerprint)
 WHERE status NOT IN ('succeeded','failed','cancelled');
CREATE UNIQUE INDEX IF NOT EXISTS one_repair ON tasks(parent) WHERE parent IS NOT NULL
 AND status NOT IN ('succeeded','failed','cancelled','blocked');

CREATE TABLE IF NOT EXISTS task_graph_nodes(
 task_id INTEGER PRIMARY KEY REFERENCES tasks(id),
 parent_task_id INTEGER NOT NULL REFERENCES tasks(id),
 root_task_id INTEGER NOT NULL REFERENCES tasks(id),
 depth INTEGER NOT NULL CHECK(depth>=1),
 local_key TEXT NOT NULL,
 raw_objective TEXT NOT NULL,
 acceptance TEXT NOT NULL,
 UNIQUE(parent_task_id,local_key),
 CHECK(task_id!=parent_task_id)
);
CREATE INDEX IF NOT EXISTS task_graph_root
 ON task_graph_nodes(root_task_id);
CREATE INDEX IF NOT EXISTS task_graph_parent
 ON task_graph_nodes(parent_task_id);

CREATE TABLE IF NOT EXISTS task_graph_dependencies(
 task_id INTEGER NOT NULL REFERENCES tasks(id),
 requires_task_id INTEGER NOT NULL REFERENCES tasks(id),
 PRIMARY KEY(task_id,requires_task_id),
 CHECK(task_id!=requires_task_id)
);

CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES tasks,
 attempt INTEGER NOT NULL, started REAL NOT NULL, ended REAL, reason TEXT, digest TEXT);
CREATE TABLE IF NOT EXISTS checkpoints(id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES tasks,
 session_id TEXT NOT NULL REFERENCES sessions, digest TEXT NOT NULL, created REAL NOT NULL, evidence TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,task_id INTEGER,kind TEXT NOT NULL,
 message TEXT NOT NULL,created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS memories(id INTEGER PRIMARY KEY,project_id INTEGER NOT NULL REFERENCES projects,
 task_id INTEGER NOT NULL REFERENCES tasks,digest TEXT NOT NULL, summary TEXT NOT NULL, created REAL NOT NULL,
 UNIQUE(task_id,digest));
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS api_requests(id INTEGER PRIMARY KEY,task_id INTEGER,session_id TEXT,
 purpose TEXT NOT NULL, started REAL NOT NULL, status TEXT NOT NULL DEFAULT 'reserved',
 request_bytes INTEGER NOT NULL, input_tokens INTEGER,output_tokens INTEGER);
CREATE TABLE IF NOT EXISTS outbox(id INTEGER PRIMARY KEY,event_id INTEGER UNIQUE NOT NULL REFERENCES events,
 attempts INTEGER NOT NULL DEFAULT 0,due REAL NOT NULL,sent REAL, dead INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS protected_tests(project_id INTEGER NOT NULL REFERENCES projects,
 path TEXT NOT NULL, digest TEXT NOT NULL, checkpoint TEXT NOT NULL,
 PRIMARY KEY(project_id,path));
CREATE TABLE IF NOT EXISTS sources(id INTEGER PRIMARY KEY,project_id INTEGER NOT NULL REFERENCES projects,
 url TEXT NOT NULL,UNIQUE(project_id,url));
CREATE TABLE IF NOT EXISTS research_notes(id INTEGER PRIMARY KEY,project_id INTEGER NOT NULL REFERENCES projects,
 source TEXT NOT NULL, digest TEXT NOT NULL, body TEXT NOT NULL, created REAL NOT NULL,
 UNIQUE(project_id,source,digest));
CREATE TABLE IF NOT EXISTS controller_runs(id TEXT PRIMARY KEY,pid INTEGER NOT NULL,
 mode TEXT NOT NULL,once_only INTEGER NOT NULL,started REAL NOT NULL,ended REAL,
 status TEXT NOT NULL,last_heartbeat REAL NOT NULL,elapsed_seconds REAL NOT NULL DEFAULT 0,
 max_heartbeat_gap_seconds REAL NOT NULL DEFAULT 0,ticks INTEGER NOT NULL DEFAULT 0,
 last_outcome TEXT NOT NULL DEFAULT '',reason TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS supervision(id INTEGER PRIMARY KEY CHECK(id=1),
 pid INTEGER NOT NULL, status TEXT NOT NULL, starts INTEGER NOT NULL DEFAULT 0,
 child_pid INTEGER, updated REAL NOT NULL, reason TEXT NOT NULL DEFAULT '');
"""

class Store:
    def __init__(self, root, clock=time.time):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        st=self.root.stat()
        if st.st_uid!=os.geteuid() or st.st_mode & 0o077:
            raise ValueError("unsafe_state_permissions")
        self.path = self.root / "state.sqlite3"
        self.clock = clock
        c=self.connect()
        try:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA)
        finally:
            c.close()

    def connect(self):
        c = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA synchronous=FULL")
        return c

    @contextmanager
    def tx(self):
        c = self.connect()
        try:
            c.execute("BEGIN IMMEDIATE")
            yield c
            c.commit()
        except BaseException:
            c.rollback()
            raise
        finally:
            c.close()

    def read(self, sql, args=()):
        c = self.connect()
        try:
            return [dict(r) for r in c.execute(sql, args)]
        finally:
            c.close()

    def setting(self, key, default=""):
        row = self.read("SELECT value FROM settings WHERE key=?", (key,))
        return row[0]["value"] if row else default

    @staticmethod
    def put(c, key, value):
        c.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                  (key, str(value)))
        if key in ("api_reason", "api_until"):
            import uuid
            c.execute(
                "INSERT INTO settings VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET "
                "value=excluded.value",
                ("api_recovery:generation", uuid.uuid4().hex),
            )


    @staticmethod
    def value(c, key, default=""):
        r = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return r[0] if r else default

    def event(self, c, task, kind, message, notify=False):
        eid = c.execute("INSERT INTO events(task_id,kind,message,created) VALUES(?,?,?,?)",
                        (task,kind,message[:500],self.clock())).lastrowid
        if notify:
            c.execute("INSERT INTO outbox(event_id,due) VALUES(?,?)",(eid,self.clock()))

    def project(self, name, goal):
        if not name.strip() or len(name)>80 or not goal.strip() or len(goal.encode())>8192:
            raise ValueError("invalid_project")
        with self.tx() as c:
            return c.execute("INSERT INTO projects(name,goal) VALUES(?,?)",(name,goal)).lastrowid

    def add_task(self,c,project,title,objective,kind,fingerprint,allowance,parent=None):
        now=self.clock()
        task=c.execute("""INSERT INTO tasks(project_id,title,objective,kind,fingerprint,allowance,
           parent,created,available) VALUES(?,?,?,?,?,?,?,?,?)""",
           (project,title,objective,kind,fingerprint,allowance,parent,now,now)).lastrowid
        self.event(c,task,"queued",kind)
        return task

    def submit(self,project,title,objective,kind,allowance):
        import hashlib
        if not title.strip() or len(title)>150 or not objective.strip() or len(objective.encode())>8192:
            raise ValueError("invalid_task")
        fingerprint=hashlib.sha256((kind+"\0"+objective).encode()).hexdigest()
        with self.tx() as c:
            if not c.execute("SELECT 1 FROM projects WHERE id=? AND active=1",(project,)).fetchone():
                raise ValueError("invalid_project")
            return self.add_task(c,project,title,objective,kind,fingerprint,allowance)

    def task(self,id):
        r=self.read("SELECT * FROM tasks WHERE id=?",(id,))
        return r[0] if r else None

    def claim(self):
        now=self.clock()
        with self.tx() as c:
            if self.value(c,"paused")=="1" or self.api_blocked(c,now):
                return None
            if c.execute("SELECT 1 FROM tasks WHERE status='running'").fetchone():
                return None
            r=c.execute("""SELECT t.id FROM tasks t JOIN projects p ON t.project_id=p.id
              WHERE t.status IN ('queued','api_wait') AND t.desired='' AND p.active=1
              AND t.attempts<t.allowance AND t.available<=?
              AND NOT EXISTS (
                  SELECT 1
                  FROM task_graph_dependencies d
                  JOIN tasks prerequisite
                    ON prerequisite.id=d.requires_task_id
                  WHERE d.task_id=t.id
                    AND prerequisite.status!='succeeded'
              )
              AND NOT EXISTS (
                  SELECT 1
                  FROM task_graph_nodes n
                  JOIN tasks child ON child.id=n.task_id
                  WHERE n.parent_task_id=t.id
                    AND child.status!='succeeded'
              )
              AND NOT EXISTS (
                  WITH RECURSIVE ancestors(id) AS (
                      SELECT parent_task_id
                      FROM task_graph_nodes
                      WHERE task_id=t.id
                      UNION
                      SELECT n.parent_task_id
                      FROM task_graph_nodes n
                      JOIN ancestors a ON n.task_id=a.id
                  )
                  SELECT 1
                  FROM ancestors a
                  JOIN tasks ancestor ON ancestor.id=a.id
                  WHERE ancestor.status IN ('paused','cancelled')
                     OR ancestor.desired!=''
              )
              ORDER BY CASE t.kind WHEN 'repair' THEN 0 WHEN 'work' THEN 1 ELSE 2 END,t.id LIMIT 1""",(now,)).fetchone()
            if not r:
                return None
            id=r[0]
            c.execute("UPDATE tasks SET status='running',attempts=attempts+1,started=COALESCE(started,?) WHERE id=?",(now,id))
            if c.execute("""
                SELECT 1
                FROM task_graph_nodes
                WHERE parent_task_id=?
            """, (id,)).fetchone() and not c.execute("""
                SELECT 1 FROM events
                WHERE task_id=? AND kind='graph_integration_started'
            """, (id,)).fetchone():
                # Verified child completion is meaningful graph progress.
                # Keep attempts, rotations, sessions, and request history.
                c.execute(
                    "UPDATE tasks SET stale=0 WHERE id=?",
                    (id,)
                )

                self.event(
                    c,id,"graph_integration_started",
                    "all child tasks completed"
                )

            self.event(c,id,"claimed","new attempt")
            return dict(c.execute("SELECT * FROM tasks WHERE id=?",(id,)).fetchone())

    def new_session(self,id):
        with self.tx() as c:
            t=c.execute("SELECT * FROM tasks WHERE id=?",(id,)).fetchone()
            if t["status"]!="running" or t["desired"] or self.value(c,"paused")=="1":
                return None
            session=uuid.uuid4().hex
            c.execute("INSERT INTO sessions(id,task_id,attempt,started) VALUES(?,?,?,?)",
                      (session,id,t["attempts"],self.clock()))
            self.event(c,id,"session_started",session)
            return session

    def session_end(self,id,session,reason,digest,evidence,*,feedback=None):
        with self.tx() as c:
            t=c.execute("SELECT * FROM tasks WHERE id=?",(id,)).fetchone()
            if t["status"]!="running":
                raise ValueError("task_not_running")
            n=c.execute("UPDATE sessions SET ended=?,reason=?,digest=? WHERE id=? AND task_id=? AND ended IS NULL",
                        (self.clock(),reason,digest,session,id)).rowcount
            if n!=1:
                raise ValueError("session_already_closed")
            if digest:
                c.execute("INSERT INTO checkpoints(task_id,session_id,digest,created,evidence) VALUES(?,?,?,?,?)",
                          (id,session,digest,self.clock(),evidence[:1000]))
                # Revisited candidates (including A -> B -> A) are not progress.
                seen=c.execute("SELECT 1 FROM checkpoints WHERE task_id=? AND digest=? AND session_id<>? LIMIT 1",
                               (id,digest,session)).fetchone()
                changed=t["last_hash"]!=digest and not seen
                c.execute("UPDATE tasks SET last_hash=?,stale=?,rotations=rotations+1 WHERE id=?",
                          (digest,0 if changed else t["stale"]+1,id))
            else:
                c.execute("UPDATE tasks SET rotations=rotations+1,stale=stale+1 WHERE id=?",(id,))
            self.event(c,id,"session_end",reason)
            from .feedback_store import save_feedback, clear_feedback

            if feedback is not None:
                if (
                    not digest
                    or evidence != "verification_failed"
                    or reason not in (
                        "verification_failed",
                        "context_rotate",
                    )
                ):
                    raise ValueError("invalid_feedback_boundary")

                save_feedback(
                    self, c, id, session, digest, feedback
                )
            else:
                # Preserve verified diagnostic metadata only when
                # the candidate is unchanged and work was interrupted.
                preserve_feedback = (
                    bool(digest)
                    and digest == t["last_hash"]
                    and not evidence
                    and reason in (
                        "context_rotate",
                        "provider_context",
                        "payload",
                        "timeout",
                        "interrupted",
                        "operator_stop",
                        "upstream",
                    )
                )

                if not preserve_feedback:
                    clear_feedback(c, id)

            return dict(c.execute("SELECT * FROM tasks WHERE id=?",(id,)).fetchone())

    def session_boundary(self,cfg,session):
        rows=self.read("SELECT input_tokens,output_tokens FROM api_requests WHERE session_id=? ORDER BY id DESC",
                       (session,))
        if len(rows)>=cfg.max_requests_per_session:
            return True
        return any(type(r["input_tokens"]) is int and
                   r["input_tokens"]+max(0,r["output_tokens"] or 0)>=cfg.context_rotate_token_limit
                   for r in rows)

    def finish(self,id,status,reason,summary="",delay=0,tests=None):
        with self.tx() as c:
            t=c.execute("SELECT * FROM tasks WHERE id=?",(id,)).fetchone()
            if t["status"]!="running":
                raise ValueError("task_not_running")

            from .recovery_safety import record_security_failure

            record_security_failure(
                self, c, id, reason
            )

            from .recovery_incident import bind_task_incident
            if status in ("blocked", "api_wait"):
                bind_task_incident(self, c, id, reason)

            if t["desired"]=="cancel":
                status="cancelled"; reason="operator_cancel"
            elif t["desired"]=="pause" or self.value(c,"paused")=="1":
                status="paused"; reason="operator_pause"
            if status=="queued" and t["attempts"]>=t["allowance"]:
                status="blocked"
            c.execute("UPDATE tasks SET status=?,desired='',reason=?,available=? WHERE id=?",
                      (status,reason,self.clock()+delay,id))
            self.event(c,id,status,reason,status in ("blocked","succeeded","failed","waiting_approval"))
            if tests is not None and t["last_hash"] and status=="succeeded":
                for path,digest in tests.items():
                    c.execute("INSERT OR IGNORE INTO protected_tests VALUES(?,?,?,?)",
                              (t["project_id"],path,digest,t["last_hash"]))
            if summary and t["last_hash"] and status=="succeeded":

                from .source_evidence import (
                    MAX_READONLY_MEMORY_CHARS
                )

                limit = (
                    MAX_READONLY_MEMORY_CHARS
                    if reason.startswith("source_reference_verified=")
                    and reason.endswith(";semantic_review_pending")
                    else 1000
                )

                c.execute("INSERT OR IGNORE INTO memories(project_id,task_id,digest,summary,created) VALUES(?,?,?,?,?)",
                          (t["project_id"],id,t["last_hash"],summary[:limit],self.clock()))
            if status=="succeeded" and t["parent"]:
                p=c.execute("SELECT * FROM tasks WHERE id=?",(t["parent"],)).fetchone()
                if p and p["status"]=="waiting_repair" and not p["desired"]:
                    c.execute("UPDATE tasks SET status='queued',stale=0,allowance=MAX(allowance,attempts+1),available=?,reason='repair_verified' WHERE id=?",
                              (self.clock(),p["id"]))
                    self.event(c,p["id"],"repair_verified","same ID resumed")
            elif t["parent"] and status in ("failed","blocked","cancelled"):
                c.execute("UPDATE tasks SET status='blocked',reason='repair_unsuccessful' WHERE id=? AND status='waiting_repair'",(t["parent"],))
                self.event(c,t["parent"],"blocked","repair_unsuccessful",True)
            return status

    def recover(self):
        """Only called after acquiring the controller's exclusive OS lock."""
        with self.tx() as c:
            # A reserved request may have reached the upstream before a crash.
            # Keep it charged to both caps; never infer that it was not sent.
            c.execute("UPDATE api_requests SET status='ambiguous' WHERE status='reserved'")
            rows=list(c.execute("SELECT * FROM tasks WHERE status='running'"))
            for t in rows:
                c.execute("UPDATE sessions SET ended=?,reason='controller_crash' WHERE task_id=? AND ended IS NULL",
                          (self.clock(),t["id"]))
                status=("cancelled" if t["desired"]=="cancel" else "paused" if t["desired"]=="pause"
                         or self.value(c,"paused")=="1" else "queued" if t["attempts"]<t["allowance"] else "blocked")
                c.execute("UPDATE tasks SET status=?,desired='',reason='controller_crash',available=? WHERE id=?",
                          (status,self.clock(),t["id"]))
                self.event(c,t["id"],"recovered",status)
            return len(rows)

    def start_run(self,mode,once=False):
        """Caller holds worker_lock; run IDs are independent from task/session IDs."""
        run_id=uuid.uuid4().hex
        now=self.clock()
        with self.tx() as c:
            c.execute("UPDATE controller_runs SET status='interrupted',ended=last_heartbeat,reason='unclean_exit' WHERE status='running'")
            c.execute("""INSERT INTO controller_runs(id,pid,mode,once_only,started,status,last_heartbeat)
                VALUES(?,?,?,?,?,'running',?)""",(run_id,os.getpid(),mode,int(once),now,now))
            self.event(c,None,"controller_started",run_id)
        return run_id

    def end_run(self,run_id,failed=False):
        with self.tx() as c:
            c.execute("UPDATE controller_runs SET status=?,ended=?,reason=? WHERE id=? AND status='running'",
                      ("failed" if failed else "stopped",self.clock(),"controller_error" if failed else "graceful_stop",run_id))
            self.event(c,None,"controller_failed" if failed else "controller_stopped",run_id,failed)

    def control(self,action,id=None):
        with self.tx() as c:
            return self.control_in_tx(c,action,id)

    def control_in_tx(self,c,action,id=None):
        if action=="stopall":
            self.put(c,"recovery:emergency_stop",1)
            self.put(c,"paused",1)
            c.execute("UPDATE tasks SET desired='cancel' WHERE status='running'")
            c.execute("UPDATE tasks SET status='cancelled' WHERE status IN ('queued','paused','api_wait','waiting_repair','waiting_approval')")
            self.event(c,None,"stopall","operator emergency stop")
            return
        if id is None:
            if action=="pause":
                self.put(c,"paused",1)
                c.execute("UPDATE tasks SET desired='pause' WHERE status='running' AND desired=''")
            elif action=="resume":
                self.put(c,"paused",0)
            else:
                raise ValueError("task_id_required")
            self.event(c,None,action,"global queue")
            return
        t=c.execute("SELECT * FROM tasks WHERE id=?",(id,)).fetchone()
        if not t:
            raise ValueError("task_missing")
        if action=="resume" and t["status"]=="paused":
            if not c.execute("UPDATE tasks SET status='queued',desired='',available=? WHERE id=? AND attempts<allowance",(self.clock(),id)).rowcount:
                raise ValueError("attempt_limit; operator retry required")
        elif action=="pause" and t["status"] in ("running","queued","api_wait"):
            if t["status"]=="running":
                c.execute("UPDATE tasks SET desired='pause' WHERE id=? AND desired=''",(id,))
            else:
                c.execute("UPDATE tasks SET status='paused' WHERE id=?",(id,))
        elif action=="cancel" and t["status"] not in ("succeeded","cancelled","failed"):
            if t["status"]=="running":
                c.execute("UPDATE tasks SET desired='cancel' WHERE id=?",(id,))
            else:
                c.execute("UPDATE tasks SET status='cancelled',desired='' WHERE id=?",(id,))
            if t["parent"]:
                c.execute("UPDATE tasks SET status='blocked',reason='repair_cancelled' WHERE id=? AND status='waiting_repair'",(t["parent"],))
            c.execute("UPDATE tasks SET status='cancelled' WHERE parent=? AND status IN ('queued','paused','api_wait','waiting_approval')",(id,))
            c.execute("UPDATE tasks SET desired='cancel' WHERE parent=? AND status='running'",(id,))
        else:
            raise ValueError("invalid_transition")
        from .graph_store import apply_graph_operator_control
        apply_graph_operator_control(self, c, id, action)
        self.event(c,id,action,"operator")


    def may_continue(self,id):
        t=self.task(id)
        return bool(t and t["status"]=="running" and not t["desired"] and self.setting("paused")!="1")

    @classmethod
    def api_blocked(cls,c,now):
        # Auth/credit failures require an explicit operator clear, even after a
        # clock jump or a long shutdown. An arbitrary expiry is not permission.
        reason = cls.value(c, "api_reason")

        if cls.value(
            c, "recovery:require_verified_api", "0"
        ) == "1":
            from .api_recovery_policy import RECOVERABLE_REASONS

            if reason in RECOVERABLE_REASONS:
                return True

        return (
            reason in ("auth", "quota")
            or float(cls.value(c, "api_until", "0")) > now
        )

    def reserve(self,cfg,task,session,purpose,nbytes):
        if purpose == "recovery_probe":
            raise ValueError("recovery_reservation_required")
        now=self.clock()
        with self.tx() as c:
            if self.value(c,"paused")=="1" or self.api_blocked(c,now):
                raise ValueError("api_paused")
            if session is not None:
                if not c.execute("SELECT 1 FROM sessions WHERE id=? AND task_id=? AND ended IS NULL",(session,task)).fetchone():
                    raise ValueError("session_closed")
            if task is not None:
                t=c.execute("SELECT status,desired FROM tasks WHERE id=?",(task,)).fetchone()
                if not t or t["status"]!="running" or t["desired"]:
                    raise ValueError("task_not_running")
            if c.execute("SELECT count(*) FROM api_requests WHERE started>=?",(now-now%86400,)).fetchone()[0]>=cfg.max_requests_per_day:
                raise ValueError("daily_request_limit")
            if task is not None and c.execute("SELECT count(*) FROM api_requests WHERE task_id=?",(task,)).fetchone()[0]>=cfg.max_requests_per_task:
                raise ValueError("task_request_limit")
            if purpose == "direct_patch":
                from .patch_budget import denial
                denied = denial(c, cfg, task, session)
                if denied:
                    raise ValueError(denied)
            return c.execute("INSERT INTO api_requests(task_id,session_id,purpose,started,request_bytes) VALUES(?,?,?,?,?)",
                             (task,session,purpose,now,nbytes)).lastrowid

    def complete_request(self,id,status,usage=None):
        usage=usage or {}
        def number(k):
            v=usage.get(k)
            return v if type(v) is int and 0<=v<2**63 else None
        with self.tx() as c:
            c.execute("UPDATE api_requests SET status=?,input_tokens=?,output_tokens=? WHERE id=? AND status='reserved'",
                      (status,number("input_tokens"),number("output_tokens"),id))
