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
CREATE TABLE IF NOT EXISTS project_fairness(
 project_id INTEGER PRIMARY KEY REFERENCES projects(id),
 served INTEGER NOT NULL DEFAULT 0 CHECK(served>=0),
 last_claim REAL
);
CREATE TABLE IF NOT EXISTS task_completions(
 id INTEGER PRIMARY KEY,
 task_id INTEGER NOT NULL REFERENCES tasks(id),
 session_id TEXT NOT NULL REFERENCES sessions(id),
 attempt INTEGER NOT NULL CHECK(attempt>=0),
 process_exit INTEGER,
 execution_status TEXT NOT NULL CHECK(execution_status IN ('completed','failed','interrupted','unknown')),
 verification_status TEXT NOT NULL CHECK(verification_status IN ('passed','failed','missing','stale','not_run')),
 status TEXT NOT NULL CHECK(status IN ('VERIFIED','FAILED','INTERRUPTED','UNKNOWN','MOCK','REVIEW_REQUIRED')),
 verifier TEXT NOT NULL DEFAULT '',
 evidence TEXT NOT NULL DEFAULT '',
 candidate_digest TEXT NOT NULL DEFAULT '',
 verification_digest TEXT NOT NULL DEFAULT '',
 verification_mode TEXT NOT NULL DEFAULT 'unknown',
 expected_tests INTEGER,
 actual_tests INTEGER,
 payload TEXT NOT NULL,
 recorded REAL NOT NULL,
 UNIQUE(task_id,session_id,attempt),
 UNIQUE(session_id)
);
CREATE INDEX IF NOT EXISTS task_completions_task
 ON task_completions(task_id, id DESC);
CREATE TABLE IF NOT EXISTS verification_receipts(
 session_id TEXT PRIMARY KEY REFERENCES task_completions(session_id),
 public_key TEXT NOT NULL, message BLOB NOT NULL, signature BLOB NOT NULL
);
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
            # Dedicated bootstrap connection. During a SQLite table rebuild
            # DROP must not cascade into tables referencing the original name.
            # Check every FK before committing the rebuild. Runtime connections
            # always have enforcement enabled.
            c.execute("PRAGMA foreign_keys=OFF")
            c.execute("PRAGMA legacy_alter_table=ON")
            try:
                c.executescript("BEGIN IMMEDIATE;\n" + SCHEMA)
                self._migrate_completion_schema(c)
                c.commit()
            except BaseException:
                c.rollback()
                raise
        finally:
            c.close()

    @staticmethod
    def _migrate_completion_schema(c):
        """Keep temporary pre-V9 databases readable while extending the contract."""
        columns = {
            row["name"] for row in c.execute(
                "PRAGMA table_info(task_completions)"
            )
        }
        schema = c.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' "
            "AND name='task_completions'"
        ).fetchone()[0] or ""
        additions = {
            "candidate_digest": "TEXT NOT NULL DEFAULT ''",
            "verification_digest": "TEXT NOT NULL DEFAULT ''",
            "verification_mode": "TEXT NOT NULL DEFAULT 'unknown'",
            "expected_tests": "INTEGER",
            "actual_tests": "INTEGER",
        }
        if "'MOCK'" in schema and "'REVIEW_REQUIRED'" in schema:
            for name, definition in additions.items():
                if name not in columns:
                    c.execute(
                        "ALTER TABLE task_completions ADD COLUMN "
                        + name + " " + definition
                    )
            return

        # SQLite cannot alter a CHECK constraint. Rebuild only this local
        # completion table, preserving all durable records and user indexes.
        # Do not use executescript here. It can issue an implicit COMMIT and
        # break the migration's rollback guarantee.
        dependent_sql = [
            row["sql"] for row in c.execute(
                "SELECT sql FROM sqlite_master "
                "WHERE type IN ('index','trigger') AND tbl_name='task_completions' "
                "AND sql IS NOT NULL ORDER BY type, rowid"
            )
        ]
        c.execute("""
            CREATE TABLE task_completions_v9(
                id INTEGER PRIMARY KEY,
                task_id INTEGER NOT NULL REFERENCES tasks(id),
                session_id TEXT NOT NULL REFERENCES sessions(id),
                attempt INTEGER NOT NULL CHECK(attempt>=0),
                process_exit INTEGER,
                execution_status TEXT NOT NULL CHECK(execution_status IN ('completed','failed','interrupted','unknown')),
                verification_status TEXT NOT NULL CHECK(verification_status IN ('passed','failed','missing','stale','not_run')),
                status TEXT NOT NULL CHECK(status IN ('VERIFIED','FAILED','INTERRUPTED','UNKNOWN','MOCK','REVIEW_REQUIRED')),
                verifier TEXT NOT NULL DEFAULT '',
                evidence TEXT NOT NULL DEFAULT '',
                candidate_digest TEXT NOT NULL DEFAULT '',
                verification_digest TEXT NOT NULL DEFAULT '',
                verification_mode TEXT NOT NULL DEFAULT 'unknown',
                expected_tests INTEGER,
                actual_tests INTEGER,
                payload TEXT NOT NULL,
                recorded REAL NOT NULL,
                UNIQUE(task_id,session_id,attempt),
                UNIQUE(session_id)
            )
        """)
        target_columns = {r["name"] for r in c.execute("PRAGMA table_info(task_completions_v9)")}
        if columns - target_columns:
            raise ValueError("completion_migration_unknown_columns")
        legacy_select = {
            name: name if name in columns else default
            for name, default in {
                "candidate_digest": "''",
                "verification_digest": "''",
                "verification_mode": "'unknown'",
                "expected_tests": "NULL",
                "actual_tests": "NULL",
            }.items()
        }
        c.execute(
            """INSERT INTO task_completions_v9(
                id,task_id,session_id,attempt,process_exit,execution_status,
                verification_status,status,verifier,evidence,candidate_digest,
                verification_digest,verification_mode,expected_tests,actual_tests,
                payload,recorded
            ) SELECT id,task_id,session_id,attempt,process_exit,execution_status,
                verification_status,status,verifier,evidence,
                COALESCE({candidate_digest},''),
                COALESCE({verification_digest},''),
                COALESCE({verification_mode},'unknown'),
                {expected_tests},{actual_tests},payload,recorded
            FROM task_completions""".format(**legacy_select)
        )
        c.execute("DROP TABLE task_completions")
        c.execute("ALTER TABLE task_completions_v9 RENAME TO task_completions")
        for sql in dependent_sql:
            c.execute(sql)

        # The migration is allowed to fail closed if existing rows or foreign
        # keys are inconsistent. The caller rolls the complete transaction
        # back, retaining the legacy schema for diagnosis and retry.
        integrity = c.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise ValueError("completion_migration_integrity_failed")
        foreign_keys = c.execute("PRAGMA foreign_key_check").fetchall()
        if foreign_keys:
            raise ValueError("completion_migration_foreign_key_failed")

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
              LEFT JOIN project_fairness f ON f.project_id=t.project_id
              WHERE t.status IN ('queued','api_wait') AND t.desired='' AND p.active=1
              AND (t.attempts<t.allowance OR (
                  ?='1' AND t.reason IN ('rate_limit','upstream','timeout','model_unavailable')
              )) AND t.available<=?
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
              ORDER BY CASE t.kind WHEN 'repair' THEN 0 WHEN 'work' THEN 1 ELSE 2 END,
                       COALESCE(f.served,0), t.id LIMIT 1""",
                (self.value(c, "runtime:temporary_retry_unbounded", "0"), now),
            ).fetchone()
            if not r:
                return None
            id=r[0]
            c.execute("UPDATE tasks SET status='running',attempts=attempts+1,started=COALESCE(started,?) WHERE id=?",(now,id))
            project_id = c.execute(
                "SELECT project_id FROM tasks WHERE id=?", (id,)
            ).fetchone()[0]
            c.execute(
                """INSERT INTO project_fairness(project_id,served,last_claim)
                   VALUES(?,?,?)
                   ON CONFLICT(project_id) DO UPDATE SET
                     served=project_fairness.served+1,
                     last_claim=excluded.last_claim""",
                (project_id, 1, now),
            )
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
            if c.execute("SELECT 1 FROM sessions WHERE task_id=? AND attempt=? AND ended IS NULL",
                         (id, t["attempts"])).fetchone():
                raise ValueError("session_already_active")
            session=uuid.uuid4().hex
            c.execute("INSERT INTO sessions(id,task_id,attempt,started) VALUES(?,?,?,?)",
                      (session,id,t["attempts"],self.clock()))
            self.event(c,id,"session_started",session)
            return session

    def _record_completion_in_tx(
        self, c, task_id, session_id, attempt, *, process_exit,
        execution_status, verification_status, evidence, verifier,
        payload=None, allow_closed=False, candidate_digest="",
        trusted_verification=None, finalizing=False
    ):
        """Persist one immutable task completion while the caller owns tx."""
        if type(task_id) is not int or task_id <= 0:
            raise ValueError("completion_task_identity_invalid")
        if not isinstance(session_id, str) or not session_id:
            raise ValueError("completion_session_identity_invalid")
        if type(attempt) is not int or attempt < 0:
            raise ValueError("completion_attempt_identity_invalid")
        if execution_status not in {"completed", "failed", "interrupted", "unknown"}:
            raise ValueError("completion_execution_status_invalid")
        if verification_status not in {"passed", "failed", "missing", "stale", "not_run"}:
            raise ValueError("completion_verification_status_invalid")
        if process_exit is not None and type(process_exit) is not int:
            raise ValueError("completion_exit_invalid")
        if not isinstance(evidence, str) or len(evidence.encode("utf-8")) > 1000:
            raise ValueError("completion_evidence_invalid")
        if not isinstance(verifier, str) or len(verifier) > 120:
            raise ValueError("completion_verifier_invalid")

        task = c.execute("SELECT id,status,attempts FROM tasks WHERE id=?", (task_id,)).fetchone()
        if not task:
            raise ValueError("completion_task_not_found")
        session = c.execute(
            "SELECT id,task_id,attempt,ended,digest FROM sessions WHERE id=?",
            (session_id,),
        ).fetchone()
        if not session:
            raise ValueError("completion_session_not_found")
        if session["task_id"] != task_id:
            raise ValueError("completion_task_session_mismatch")
        if session["attempt"] != attempt:
            raise ValueError("completion_attempt_mismatch")
        if task["attempts"] != attempt:
            raise ValueError("completion_stale_attempt")
        latest = c.execute(
            "SELECT id FROM sessions WHERE task_id=? ORDER BY rowid DESC LIMIT 1", (task_id,)
        ).fetchone()
        if latest["id"] != session_id:
            raise ValueError("completion_stale")
        if session["ended"] is not None and not allow_closed:
            raise ValueError("completion_stale")
        if task["status"] != "running":
            raise ValueError("completion_task_not_running")
        if c.execute(
            "SELECT 1 FROM task_completions WHERE session_id=? OR "
            "(task_id=? AND session_id=? AND attempt=?)",
            (session_id, task_id, session_id, attempt),
        ).fetchone():
            raise ValueError("completion_duplicate")

        from .completion_contract import TrustedVerification, authenticate

        if trusted_verification is not None and type(trusted_verification) is not TrustedVerification:
            raise ValueError("completion_verification_evidence_invalid")
        receipt = None
        trusted = trusted_verification
        if trusted is not None:
            if (
                type(trusted.task_id) is not int or type(trusted.attempt) is not int
                or type(trusted.session_id) is not str
                or trusted.task_id != task_id
                or trusted.session_id != session_id
                or trusted.attempt != attempt
            ):
                raise ValueError("completion_verification_identity_mismatch")
            if (
                type(candidate_digest) is not str
                or type(trusted.candidate_digest) is not str
                or type(trusted.verification_digest) is not str
                or (allow_closed and session["digest"] != candidate_digest)
                or candidate_digest != trusted.candidate_digest
                or trusted.candidate_digest != trusted.verification_digest
                or len(candidate_digest) != 64
                or any(ch not in "0123456789abcdef" for ch in candidate_digest)
            ):
                raise ValueError("completion_candidate_digest_mismatch")
            if (any(type(value) is not str for value in
                    (trusted.evidence, trusted.verifier_id, trusted.mode, trusted.outcome))
                    or len(trusted.evidence.encode()) > 1000 or len(trusted.verifier_id) > 120):
                raise ValueError("completion_verification_evidence_invalid")
            if trusted.mode not in {"real", "mock", "research", "readonly"}:
                raise ValueError("completion_verification_mode_invalid")
            if trusted.outcome not in {"passed", "failed", "interrupted", "review_required"}:
                raise ValueError("completion_verification_outcome_invalid")
            if trusted.process_exit is not None and type(trusted.process_exit) is not int:
                raise ValueError("completion_exit_invalid")
            if trusted.expected_tests is not None and (
                type(trusted.expected_tests) is not int or trusted.expected_tests < 1
            ):
                raise ValueError("completion_expected_tests_invalid")
            if trusted.actual_tests is not None and (
                type(trusted.actual_tests) is not int or trusted.actual_tests < 0
            ):
                raise ValueError("completion_actual_tests_invalid")
            if trusted.mode == "real" and trusted.outcome == "passed" and (
                trusted.process_exit != 0
                or trusted.expected_tests is None
                or trusted.actual_tests != trusted.expected_tests
            ):
                raise ValueError("completion_verification_outcome_mismatch")
            if trusted.outcome in {"passed", "review_required"} and (
                execution_status != "completed" or verification_status != "passed"
                or process_exit not in (None, 0) or trusted.process_exit not in (None, 0)
                or evidence != trusted.evidence
            ):
                raise ValueError("completion_verification_outcome_mismatch")
            if finalizing and trusted.mode == "real" and trusted.outcome == "passed":
                receipt = authenticate(self, c, trusted)
            process_exit = trusted.process_exit
            evidence = trusted.evidence
            verifier = trusted.verifier_id
            candidate_digest = trusted.candidate_digest
            verification_digest = trusted.verification_digest
            verification_mode = trusted.mode
            expected_tests = trusted.expected_tests
            actual_tests = trusted.actual_tests
            verification_status = (
                "passed" if trusted.outcome in {"passed", "review_required"}
                else "not_run" if trusted.outcome == "interrupted"
                else "failed"
            )
            execution_status = (
                "completed" if trusted.outcome in {"passed", "failed", "review_required"}
                else "interrupted"
            )
        else:
            verification_digest = ""
            verification_mode = "unknown"
            expected_tests = None
            actual_tests = None

        if verification_status == "passed" and not evidence:
            raise ValueError("completion_missing_verification_evidence")

        trusted_grant = trusted is not None
        if trusted_grant and trusted.outcome == "interrupted":
            status = "INTERRUPTED"
        elif trusted_grant and trusted.outcome == "review_required":
            status = "REVIEW_REQUIRED"
        elif trusted_grant and trusted.outcome == "passed":
            status = (
                "VERIFIED" if receipt is not None
                else "UNKNOWN" if trusted.mode == "real"
                else "MOCK" if trusted.mode == "mock"
                else "REVIEW_REQUIRED"
            )
        elif execution_status == "interrupted":
            status = "INTERRUPTED"
        elif (
            execution_status == "failed"
            or verification_status == "failed"
            or process_exit not in (None, 0)
        ):
            status = "FAILED"
        else:
            status = "UNKNOWN"

        if status == "UNKNOWN":
            verification_status = "missing"
            evidence = ""
        record = {
            "task_id": task_id,
            "session_id": session_id,
            "attempt": attempt,
            "process_exit": process_exit,
            "execution_status": execution_status,
            "verification_status": verification_status,
            "status": status,
            "verifier": verifier,
            "evidence": evidence,
            "candidate_digest": candidate_digest,
            "verification_digest": verification_digest,
            "verification_mode": verification_mode,
            "expected_tests": expected_tests,
            "actual_tests": actual_tests,
        }
        raw = payload
        if raw is None:
            raw = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        elif not isinstance(raw, str) or len(raw.encode("utf-8")) > 8192:
            raise ValueError("completion_payload_invalid")
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            raise ValueError("completion_payload_invalid")
        if not isinstance(parsed, dict):
            raise ValueError("completion_payload_invalid")
        canonical = json.dumps(
            record, ensure_ascii=False,
            sort_keys=True, separators=(",", ":")
        )
        if json.dumps(
            parsed, ensure_ascii=False,
            sort_keys=True, separators=(",", ":")
        ) != canonical:
            raise ValueError("completion_payload_mismatch")
        raw = canonical

        c.execute(
            """INSERT INTO task_completions(
                task_id,session_id,attempt,process_exit,execution_status,
                verification_status,status,verifier,evidence,candidate_digest,
                verification_digest,verification_mode,expected_tests,actual_tests,
                payload,recorded
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (task_id, session_id, attempt, process_exit, execution_status,
             verification_status, status, verifier, evidence, candidate_digest,
             verification_digest, verification_mode, expected_tests, actual_tests,
             raw, self.clock()),
        )
        if receipt is not None:
            c.execute("INSERT INTO verification_receipts VALUES(?,?,?,?)",
                      (session_id, *receipt))
        from .completion_reporting import bounded_evidence
        metadata = {
            "task_id": task_id,
            "session_id": session_id,
            "attempt": attempt,
            "execution_status": execution_status,
            "verification_status": verification_status,
            "status": status,
            "verification_mode": verification_mode,
            "evidence": bounded_evidence(status, evidence),
        }
        self.event(
            c, task_id, "task_completion_" + status.lower(),
            json.dumps(metadata, ensure_ascii=False, sort_keys=True,
                       separators=(",", ":")),
            status in {"VERIFIED", "FAILED", "INTERRUPTED"},
        )
        return status

    def record_completion(self, task_id, session_id, attempt, **record):
        """Record an external completion after validating durable identities."""
        if "allow_closed" in record or "finalizing" in record:
            raise ValueError("completion_internal_option_denied")
        with self.tx() as c:
            return self._record_completion_in_tx(
                c, task_id, session_id, attempt, **record
            )

    def completion(self, task_id):
        rows = self.read(
            "SELECT * FROM task_completions WHERE task_id=? ORDER BY id DESC LIMIT 1",
            (task_id,),
        )
        return rows[0] if rows else None

    def session_end(self,id,session,reason,digest,evidence,*,feedback=None,completion=None,finalize=None):
        with self.tx() as c:
            t=c.execute("SELECT * FROM tasks WHERE id=?",(id,)).fetchone()
            if t["status"]!="running":
                raise ValueError("task_not_running")
            latest = c.execute("SELECT id FROM sessions WHERE task_id=? ORDER BY rowid DESC LIMIT 1",
                               (id,)).fetchone()
            if not latest or session != latest["id"]:
                raise ValueError("completion_stale")
            n=c.execute("UPDATE sessions SET ended=?,reason=?,digest=? WHERE id=? AND task_id=? AND attempt=? AND ended IS NULL",
                        (self.clock(),reason,digest,session,id,t["attempts"])).rowcount
            if n!=1:
                raise ValueError("session_already_closed")
            stopped = t["desired"] or self.value(c, "paused") == "1"
            if finalize is not None and (not completion or not digest):
                raise ValueError("completion_missing_final_result")
            if finalize is not None and stopped:
                completion = dict(process_exit=None, execution_status="interrupted",
                                  verification_status="not_run", evidence="controller_stop",
                                  verifier="controller")
                evidence = "controller_stop"
            if completion is not None:
                completion = dict(completion)
                if (
                    completion.get("trusted_verification") is not None
                    and not completion.get("candidate_digest")
                ):
                    completion["candidate_digest"] = digest
                # A simulated run must never redeem a real receipt, even if
                # a runner supplied an otherwise valid signed observation.
                simulated = finalize is not None and finalize.get("simulation") is True
                verdict = self._record_completion_in_tx(
                    c, id, session, t["attempts"], **completion,
                    allow_closed=True, finalizing=finalize is not None and not simulated,
                )
                if finalize is not None:
                    accepted = (verdict in {"MOCK", "REVIEW_REQUIRED"}
                                if simulated else verdict == "VERIFIED")
                    if accepted:
                        reason = "simulation" if simulated else "verified"
                    else:
                        reason = {"UNKNOWN": "independent_verification_required",
                                  "REVIEW_REQUIRED": "review_required",
                                  "INTERRUPTED": "operator_stop"}.get(verdict, "verification_failed")
                        evidence = reason
                    c.execute("UPDATE sessions SET reason=? WHERE id=?", (reason, session))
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

            if finalize is not None:
                status = self._finish_in_tx(
                    c, id, "succeeded" if accepted else "blocked", evidence,
                    finalize["summary"] if accepted else "",
                    tests=finalize["tests"] if accepted else None,
                )
                if status == "succeeded":
                    if finalize.get("recovery"):
                        self.put(c, "verify_recovery:" + str(id), "consumed")
                        self.event(c, id, "recovery_verified" if verdict == "VERIFIED"
                                   else "recovery_mock", digest)
                    else:
                        self.put(c, "api_failures", 0)
            return dict(c.execute("SELECT * FROM tasks WHERE id=?",(id,)).fetchone())

    def session_boundary(self,cfg,session,limits=None):
        """Apply token accounting with the provider's validated limits.

        Serialized request bytes are checked separately by the gateway and
        provider. This method only evaluates token usage recorded in the API
        ledger. A missing provider limits object keeps the conservative
        configured threshold used by offline fixtures.
        """
        rows=self.read("SELECT input_tokens,output_tokens FROM api_requests WHERE session_id=? ORDER BY id DESC",
                       (session,))
        if len(rows)>=cfg.max_requests_per_session:
            return True
        rotate_limit = getattr(limits, "rotate_tokens", None)
        if type(rotate_limit) is not int or rotate_limit < 1:
            rotate_limit = cfg.context_rotate_token_limit
        return any(type(r["input_tokens"]) is int and
                   r["input_tokens"]+max(0,r["output_tokens"] or 0)>=rotate_limit
                   for r in rows)

    def finish(self,id,status,reason,summary="",delay=0,tests=None):
        with self.tx() as c:
            return self._finish_in_tx(c, id, status, reason, summary, delay, tests)

    def _finish_in_tx(self, c, id, status, reason, summary="", delay=0, tests=None):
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
                active_sessions = list(c.execute(
                    "SELECT id,attempt FROM sessions WHERE task_id=? AND ended IS NULL",
                    (t["id"],),
                ))
                for session in active_sessions:
                    if not c.execute(
                        "SELECT 1 FROM task_completions WHERE session_id=?",
                        (session["id"],),
                    ).fetchone():
                        self._record_completion_in_tx(
                            c, t["id"], session["id"], session["attempt"],
                            process_exit=None,
                            execution_status="interrupted",
                            verification_status="not_run",
                            evidence="controller_crash",
                            verifier="controller_recovery",
                        )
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
