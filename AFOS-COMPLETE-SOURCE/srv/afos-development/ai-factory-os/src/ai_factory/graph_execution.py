"""Bounded adaptive execution policies for recursive task trees."""

import json
import re

from .task_graph import GraphLimits
from .workspace import inventory


MAX_UNVERIFIED_SPLITS = 3


def graph_membership(store, task_id):
    rows = store.read("""
        SELECT root_task_id,depth
        FROM task_graph_nodes
        WHERE task_id=?
    """, (task_id,))

    if rows:
        return rows[0]["root_task_id"], rows[0]["depth"]

    return task_id, 0


def unverified_split_count(rows,baseline_digest):
    """Count splits without a new independently tested workspace state."""

    seen = set()

    if baseline_digest:
        seen.add(baseline_digest)

    splits = 0

    for row in rows:

        if row["kind"]=="task_decomposed":
            splits += 1
            continue

        if (
            row["kind"]!="succeeded"
            or row["status"]!="succeeded"
        ):
            continue

        digest = row.get("verified_digest")
        evidence = row.get("verified_evidence") or ""

        if not digest:
            continue

        if not seen:
            seen.add(digest)
            continue

        if digest in seen:
            continue

        seen.add(digest)

        # Structural source verification is useful analysis,
        # but does not prove a newly tested workspace state.
        if re.fullmatch(
            r"unittest_passed=[1-9][0-9]*",
            evidence
        ):
            splits = 0

    return splits


def can_expand_graph(store, task_id):
    """Require verified new workspace progress before repeated expansion."""

    if is_readonly_graph_task(store,task_id):
        return False

    root_id,depth = graph_membership(store,task_id)

    if depth >= GraphLimits().max_depth:
        return False

    initial = store.read("""
        WITH members(id) AS (
            SELECT ?
            UNION
            SELECT task_id FROM task_graph_nodes
            WHERE root_task_id=?
        )
        SELECT cp.digest
        FROM checkpoints cp
        JOIN members m ON m.id=cp.task_id
        WHERE cp.digest!=''
        ORDER BY cp.id
        LIMIT 1
    """,(root_id,root_id))

    baseline = initial[0]["digest"] if initial else ""

    rows = store.read("""
        WITH members(id) AS (
            SELECT ?
            UNION
            SELECT task_id FROM task_graph_nodes
            WHERE root_task_id=?
        )
        SELECT e.kind,t.status,
               cp.digest AS verified_digest,
               cp.evidence AS verified_evidence
        FROM events e
        JOIN tasks t ON t.id=e.task_id
        JOIN members m ON m.id=t.id
        LEFT JOIN checkpoints cp ON cp.id=(
            SELECT candidate.id
            FROM checkpoints candidate
            JOIN sessions s ON s.id=candidate.session_id
            WHERE candidate.task_id=t.id
              AND candidate.created<=e.created
              AND candidate.evidence!=''
              AND s.reason='verified'
            ORDER BY candidate.id DESC LIMIT 1
        )
        WHERE e.kind IN ('task_decomposed','succeeded')
        ORDER BY e.id
    """,(root_id,root_id))

    splits = unverified_split_count(rows,baseline)

    return splits < MAX_UNVERIFIED_SPLITS


def collect_verified_child_evidence(
    store,task_id,workspace,digest,current_inventory
):
    """Collect existing source evidence from successful direct children."""

    if not re.fullmatch(r"[0-9a-f]{64}",digest):
        return []

    rows = store.read("""
        SELECT t.id,t.title,t.status,
               (
                   SELECT m.summary FROM memories m
                   WHERE m.task_id=t.id AND m.digest=?
                   ORDER BY m.id DESC LIMIT 1
               ) AS summary,
               EXISTS(
                   SELECT 1
                   FROM checkpoints cp
                   JOIN sessions s ON s.id=cp.session_id
                   WHERE cp.task_id=t.id
                     AND cp.digest=?
                     AND cp.evidence LIKE 'source_reference_verified=%'
                     AND s.reason='verified'
               ) AS verified
        FROM task_graph_nodes n
        JOIN tasks t ON t.id=n.task_id
        WHERE n.parent_task_id=?
        ORDER BY t.id
        LIMIT 8
    """,(digest,digest,task_id))

    findings = []

    for row in rows:

        if (
            row["status"]!="succeeded"
            or not row["verified"]
            or type(row["summary"]) is not str
        ):
            continue

        summary = row["summary"]

        marker = "untrusted worker note: "

        if marker in summary:
            summary = summary.split(marker,1)[1]

        ok,evidence = verify_readonly_evidence(
            workspace,digest,digest,
            summary,current_inventory
        )

        if not ok:
            continue

        used = sum(
            len(item["untrusted_finding"])
            for item in findings
        )

        if used+len(summary)>6400:
            continue

        findings.append({
            "task_id":row["id"],
            "title":row["title"],
            "checkpoint":digest,
            "verification":evidence,
            "untrusted_finding":summary
        })

    return findings


def focused_graph_prompt(store, task, project, workspace, previous):
    """Use focused objectives and real repository paths."""

    membership = store.read("""
        SELECT depth,acceptance
        FROM task_graph_nodes
        WHERE task_id=?
    """, (task["id"],))

    children = store.read("""
        SELECT task_id
        FROM task_graph_nodes
        WHERE parent_task_id=?
    """, (task["id"],))

    if not membership and not children:
        return None

    words = set(re.findall(
        r"[a-zA-Z][a-zA-Z0-9]{2,}",
        task["objective"].lower()
    ))

    current_inventory = inventory(workspace)
    paths = list(current_inventory)

    def rank(path):
        tokens = set(re.findall(
            r"[a-zA-Z][a-zA-Z0-9]{2,}",
            path.lower()
        ))

        return (
            -len(tokens & words),
            len(path),
            path
        )

    paths.sort(key=rank)

    findings = store.read("""
        SELECT t.id,t.title,t.reason,
               (
                   SELECT substr(m.summary,1,1000)
                   FROM memories m
                   WHERE m.task_id=t.id
                   ORDER BY m.id DESC LIMIT 1
               ) AS untrusted_summary
        FROM tasks t
        WHERE t.status='succeeded'
          AND (
              t.id IN (
                  SELECT task_id
                  FROM task_graph_nodes
                  WHERE parent_task_id=?
              )
              OR t.id IN (
                  SELECT requires_task_id
                  FROM task_graph_dependencies
                  WHERE task_id=?
              )
          )
        ORDER BY t.id
        LIMIT 8
    """, (task["id"],task["id"]))

    context = {
        "task_id": task["id"],
        "owner_goal": project["goal"],
        "objective": task["objective"],
        "acceptance": (
            membership[0]["acceptance"]
            if membership else task["objective"]
        ),
        "checkpoint": task["last_hash"],
        "previous_reason": previous,
        "untrusted_actual_paths": paths[:40],
        "untrusted_completed_work": findings
    }

    contract = ""

    if is_readonly_graph_task(store,task["id"]):

        child_evidence = collect_verified_child_evidence(
            store,
            task["id"],
            workspace,
            task["last_hash"],
            current_inventory
        )

        if child_evidence:
            context["verified_child_source_references"] = (
                child_evidence
            )
        contract = (
            "READ-ONLY TASK: Do not edit files, run tests "
            "or create child tasks. "
            "Report a concise finding and at least one exact "
            "source citation in the summary field. "
            "Use separate lines in this format: "
            "FINDING: your concrete result. "
            "Then EVIDENCE path:line | exact source substring. "
            "Use one to four FINDING lines and one to eight "
            "EVIDENCE lines. "
            "Keep the entire summary within 1600 characters. "
            "Use only FINDING and EVIDENCE lines, no headings, "
            "numbering, bullet prefixes or surrounding prose. "
            "The controller checks cited source lines. "
            "Do not invent file names, line numbers or quotes. "
            "READ-ONLY OUTPUT CONTRACT: Return exactly one JSON "
            "object containing only the summary string. "
            "Do not provide action, status, children or plans. "
            "If unable to produce reliable evidence, return an "
            "empty summary instead of claiming completion. "
        )

        if children:
            contract += (
                "PARENT INTEGRATION TASK: Your children have "
                "performed source inspection. Reuse their findings "
                "and independently rechecked source references. "
                "Do not repeat their repository-wide searches or "
                "create additional child tasks. "
                "Compare existing findings with the parent acceptance "
                "criterion and inspect only missing evidence. "
                "Do not claim full coverage when evidence is incomplete. "
                "Source citations are verified structurally; child "
                "conclusions remain untrusted until reviewed. "
            )

    return (
        "Execute only the current bounded task. "
        "The owner goal is background, not a request "
        "to implement the whole project in this session. "
        "Prefer execution over further planning. "
        "Start with the relevant actual repository paths. "
        "If an expected path is missing, locate its real "
        "equivalent instead of inventing paths. "
        "Read only necessary files and focused line ranges. "
        "Do not repeat repository-wide inspection. "
        "If the objective asks for source inspection only, "
        "respect the no-edit and no-test restrictions. "
        "Do not create placeholder files for read-only work. "
        "For implementation tasks make a focused source edit "
        "and run relevant tests when authorized. "
        "Preserve existing protected tests byte-for-byte. "
        "Do not access credentials, alter the host, deploy, "
        "publish or weaken isolation. "
        "Return concrete findings or implementation results "
        "in the summary, including relevant file paths. "
        "Finish with a single JSON object using the supplied "
        "output schema, without additional prose. "
        "A separate verifier determines acceptance.\n"
        + (
            ""
            if contract
            else "For done or continue, children must be empty "
                 "if that field is present in the schema. "
        )
        + contract
        + json.dumps(context,ensure_ascii=False)
    )


def is_readonly_graph_task(store, task_id):
    """Recognize explicit no-write restrictions in the full task contract."""

    rows = store.read("""
        SELECT raw_objective,acceptance
        FROM task_graph_nodes
        WHERE task_id=?
    """,(task_id,))

    if not rows:
        return False

    objective = rows[0]["raw_objective"]
    acceptance = rows[0]["acceptance"]

    # Preserve previous explicit no-write restrictions.
    if re.search(
        r"\b(?:do not edit|do not modify|"
        r"make no (?:file )?(?:changes|edits)|"
        r"source inspection only|read[- ]only)\b",
        objective,
        re.IGNORECASE
    ):
        return True

    # Inspection-only is an execution constraint.
    if re.match(
        r"^\s*(?:inspect|read|review)\s+only\b",
        objective,
        re.IGNORECASE
    ):
        return True

    if re.search(
        r"\bdo not inspect[^.\n;]{0,160}\bor make edits\b",
        objective,
        re.IGNORECASE
    ):
        return True

    # Inspect acceptance for broad no-write restrictions.
    # A restriction on protected tests alone must not convert
    # a legitimate implementation task into read-only work.
    return bool(re.search(
        r"\b(?:"
        r"source inspection only|"
        r"read[- ]only|"
        r"make no (?:file )?(?:changes|edits)|"
        r"do not (?:edit|modify|change) (?:any )?files|"
        r"no files changed|"
        r"without making (?:any )?file (?:changes|edits)"
        r")\b",
        acceptance,
        re.IGNORECASE
    ))


def verify_readonly_evidence(
    workspace,initial,digest,summary,current_inventory
):
    """Check source citations, not the semantic truth of conclusions."""

    from pathlib import Path
    from .source_evidence import (
        MAX_READONLY_EVIDENCE_CHARS,
        MAX_READONLY_CITATIONS,
        readonly_evidence_lines
    )

    if digest != initial:
        return False,"readonly_workspace_changed"

    if (
        type(summary) is not str
        or len(summary)>MAX_READONLY_EVIDENCE_CHARS
    ):
        return False,"source_evidence_invalid"

    lines = summary.splitlines()

    if not any(
        line.startswith("FINDING: ")
        and len(line[9:].strip()) >= 5
        for line in lines
    ):
        return False,"source_finding_missing"

    citations = [
        line for line in lines
        if line.startswith("EVIDENCE ")
    ]

    if not 1 <= len(citations) <= MAX_READONLY_CITATIONS:
        return False,"source_evidence_missing"

    if readonly_evidence_lines(summary) is None:
        return False,"source_evidence_invalid"

    seen = set()

    for citation in citations:

        match = re.fullmatch(
            r"EVIDENCE ([^:\n|]+):"
            r"([1-9][0-9]{0,6}) \| (.+)",
            citation
        )

        if not match:
            return False,"source_evidence_invalid"

        relative,number,quote = match.groups()
        number = int(number)

        if (
            relative not in current_inventory
            or len(quote.strip())<4
            or (relative,number) in seen
        ):
            return False,"source_evidence_invalid"

        try:
            path = Path(workspace)/relative

            if path.is_symlink():
                return False,"source_evidence_invalid"

            source = path.read_text(
                encoding="utf-8"
            ).splitlines()

        except (OSError,UnicodeError):
            return False,"source_evidence_invalid"

        if (
            number > len(source)
            or quote not in source[number-1]
        ):
            return False,"source_evidence_mismatch"

        seen.add((relative,number))

    return True,(
        "source_reference_verified="
        + str(len(seen))
        + ";semantic_review_pending"
    )


def authorize_graph_policy_retry(
    store,task_id,expected_digest,*,protocol_probe=None
):
    """Grant one additional attempt under the repaired execution policy."""

    if not re.fullmatch(
        r"[0-9a-f]{64}",expected_digest
    ):
        raise ValueError("invalid_recovery_digest")

    if not is_readonly_graph_task(store,task_id):
        raise ValueError("readonly_graph_task_required")

    key = "graph_policy_retry:"+str(task_id)

    grant_kind = "graph_policy_retry_authorized"
    previous_kind = "graph_policy_retry_consumed"

    if protocol_probe is not None:

        if not isinstance(protocol_probe,dict):
            raise ValueError("invalid_protocol_probe")

        version = protocol_probe.get("version")

        common_fields = {
            "version","checkpoint","requests","source_verified"
        }

        if (
            type(protocol_probe.get("checkpoint")) is not str
            or not re.fullmatch(
                r"[0-9a-f]{64}",protocol_probe["checkpoint"]
            )
            or type(protocol_probe.get("requests")) is not int
            or not 1<=protocol_probe["requests"]<=12
            or protocol_probe.get("source_verified") is not True
        ):
            raise ValueError("invalid_protocol_probe")

        if version=="readonly-handoff-v2":

            if (
                set(protocol_probe)!=common_fields
                or protocol_probe["requests"]>8
            ):
                raise ValueError("invalid_protocol_probe")

            grant_kind = "graph_protocol_retry_authorized"

        elif version=="readonly-handoff-v3":

            semantic_fields = {
                "expected_command_verified",
                "identical_task_objective",
                "identical_workspace"
            }

            if (
                set(protocol_probe)!=common_fields|semantic_fields
                or protocol_probe["checkpoint"]!=expected_digest
                or any(
                    protocol_probe.get(field) is not True
                    for field in semantic_fields
                )
            ):
                raise ValueError("invalid_protocol_v3_probe")

            grant_kind = "graph_protocol_v3_retry_authorized"
            previous_kind = "graph_protocol_retry_consumed"

        else:
            raise ValueError("unsupported_protocol_version")

    with store.tx() as c:

        task = c.execute(
            "SELECT * FROM tasks WHERE id=?",
            (task_id,)
        ).fetchone()

        if (
            task is None
            or task["status"]!="blocked"
            or task["reason"]!="invalid_handoff"
            or task["desired"]
            or task["attempts"]<task["allowance"]
            or task["last_hash"]!=expected_digest
        ):
            raise ValueError("invalid_graph_recovery_state")

        if (
            store.value(c,"paused")=="1"
            or store.api_blocked(c,store.clock())
        ):
            raise ValueError("graph_recovery_paused")

        if not c.execute("""
            SELECT 1 FROM projects
            WHERE id=? AND active=1
        """,(task["project_id"],)).fetchone():
            raise ValueError("inactive_project")

        if c.execute("""
            SELECT 1 FROM tasks
            WHERE status='running'
        """).fetchone():
            raise ValueError("active_worker")

        if c.execute("""
            SELECT 1 FROM sessions
            WHERE task_id=? AND ended IS NULL
        """,(task_id,)).fetchone():
            raise ValueError("open_worker_session")

        if c.execute("""
            SELECT 1 FROM task_graph_nodes
            WHERE parent_task_id=?
        """,(task_id,)).fetchone():
            raise ValueError("graph_leaf_required")

        if store.value(c,key):
            raise ValueError("outstanding_graph_retry_grant")

        if protocol_probe is not None:

            if not c.execute("""
                SELECT 1 FROM events
                WHERE task_id=? AND kind=?
            """,(task_id,previous_kind)).fetchone():
                raise ValueError("previous_recovery_not_consumed")

        if c.execute("""
            SELECT 1 FROM events
            WHERE task_id=? AND kind=?
        """,(task_id,grant_kind)).fetchone():
            raise ValueError("graph_policy_retry_already_used")

        policy = {
            "attempt":task["attempts"]+1,
            "rotations":task["rotations"],
            "stale":task["stale"],
            "digest":expected_digest
        }

        if protocol_probe is not None:
            policy["grant_kind"] = grant_kind

        store.put(c,key,json.dumps(policy))

        c.execute("""
            UPDATE tasks
            SET status='queued',
                reason='graph_policy_retry',
                allowance=attempts+1,
                available=?
            WHERE id=?
        """,(store.clock(),task_id))

        store.event(
            c,task_id,grant_kind,
            (
                json.dumps(protocol_probe,sort_keys=True)
                if protocol_probe is not None
                else "One attempt under repaired execution policy"
            )
        )



def authorize_v4_graph_recovery(
    store,project_id,root_task_id,expected_digest
):
    """Authorize one checkpoint-bound recovery batch for existing tasks."""

    from types import SimpleNamespace

    if not re.fullmatch(r"[0-9a-f]{64}",expected_digest):
        raise ValueError("invalid_recovery_digest")

    with store.tx() as c:

        if (
            store.value(c,"paused")=="1"
            or store.api_blocked(c,store.clock())
            or store.value(c,"adaptive_decomposition")!="1"
        ):
            raise ValueError("graph_recovery_paused")

        if not c.execute("""
            SELECT 1 FROM projects
            WHERE id=? AND active=1
        """,(project_id,)).fetchone():
            raise ValueError("inactive_project")

        if not c.execute("""
            SELECT 1 FROM tasks
            WHERE id=? AND project_id=? AND kind='work'
              AND parent IS NULL
              AND status NOT IN ('succeeded','cancelled','failed','paused')
              AND desired=''
        """,(root_task_id,project_id)).fetchone():
            raise ValueError("invalid_graph_root")

        if c.execute("""
            SELECT 1 FROM tasks WHERE status='running'
        """).fetchone():
            raise ValueError("active_worker")

        if c.execute("""
            SELECT 1 FROM sessions WHERE ended IS NULL
        """).fetchone():
            raise ValueError("open_worker_session")

        if c.execute("""
            SELECT 1 FROM events
            WHERE task_id=?
            AND kind='graph_v4_recovery_batch_authorized'
        """,(root_task_id,)).fetchone():
            raise ValueError("v4_recovery_batch_already_used")

        view = SimpleNamespace(
            read=lambda sql,args=():[
                dict(row) for row in c.execute(sql,args)
            ]
        )

        candidates = c.execute("""
            SELECT t.*
            FROM task_graph_nodes n
            JOIN tasks t ON t.id=n.task_id
            WHERE n.root_task_id=?
              AND t.project_id=?
              AND t.parent IS NULL
              AND t.kind='work'
              AND t.desired=''
              AND t.last_hash=?
              AND (
                  (
                      t.status='blocked'
                      AND t.reason IN ('invalid_handoff','stagnant')
                  )
                  OR (
                      t.status='paused'
                      AND t.reason='controller_stop'
                  )
              )
              AND NOT EXISTS (
                  SELECT 1
                  FROM task_graph_dependencies d
                  JOIN tasks p ON p.id=d.requires_task_id
                  WHERE d.task_id=t.id
                    AND p.status!='succeeded'
              )
              AND NOT EXISTS (
                  SELECT 1
                  FROM task_graph_nodes child
                  JOIN tasks ct ON ct.id=child.task_id
                  WHERE child.parent_task_id=t.id
                    AND ct.status!='succeeded'
              )
              AND NOT EXISTS (
                  WITH RECURSIVE ancestors(id) AS (
                      SELECT parent_task_id
                      FROM task_graph_nodes
                      WHERE task_id=t.id
                      UNION
                      SELECT n.parent_task_id
                      FROM task_graph_nodes n
                      JOIN ancestors a ON a.id=n.task_id
                  )
                  SELECT 1
                  FROM ancestors a
                  JOIN tasks ancestor ON ancestor.id=a.id
                  WHERE ancestor.status IN (
                      'paused','cancelled','failed'
                  ) OR ancestor.desired!=''
              )
            ORDER BY t.id
        """,(
            root_task_id,project_id,expected_digest
        )).fetchall()

        eligible = []

        for task in candidates:

            task_id = task["id"]

            if not is_readonly_graph_task(view,task_id):
                continue

            if store.value(
                c,"graph_policy_retry:"+str(task_id)
            ):
                continue

            if c.execute("""
                SELECT 1 FROM events
                WHERE task_id=?
                AND kind='graph_v4_recovery_authorized'
            """,(task_id,)).fetchone():
                continue

            # A first parent integration claim may reset stale.
            # Do not issue a grant whose pinned counters would
            # become invalid during that claim.
            has_children = c.execute("""
                SELECT 1 FROM task_graph_nodes
                WHERE parent_task_id=?
            """,(task_id,)).fetchone()

            if has_children and not c.execute("""
                SELECT 1 FROM events
                WHERE task_id=?
                AND kind='graph_integration_started'
            """,(task_id,)).fetchone():
                continue

            eligible.append(task)

        if not eligible:
            raise ValueError("no_eligible_v4_recovery_tasks")

        if len(eligible)>16:
            raise ValueError("v4_recovery_batch_too_large")

        granted = []

        for task in eligible:

            task_id = task["id"]

            policy = {
                "attempt":task["attempts"]+1,
                "rotations":task["rotations"],
                "stale":task["stale"],
                "digest":expected_digest,
                "grant_kind":"graph_v4_recovery_authorized"
            }

            store.put(
                c,
                "graph_policy_retry:"+str(task_id),
                json.dumps(policy)
            )

            c.execute("""
                UPDATE tasks
                SET status='queued',
                    reason='graph_policy_retry',
                    allowance=MAX(allowance,attempts+1),
                    available=?
                WHERE id=?
            """,(store.clock(),task_id))

            store.event(
                c,task_id,
                "graph_v4_recovery_authorized",
                "Single checkpoint-bound V4 recovery session"
            )

            granted.append(task_id)

        store.event(
            c,root_task_id,
            "graph_v4_recovery_batch_authorized",
            json.dumps({
                "checkpoint":expected_digest,
                "tasks":granted
            })
        )

        return granted


def consume_graph_policy_retry(store,task):
    """Consume an exact, checkpoint-bound retry grant once."""

    key = "graph_policy_retry:"+str(task["id"])

    with store.tx() as c:

        raw = store.value(c,key)

        if not raw:
            return False

        current = c.execute(
            "SELECT * FROM tasks WHERE id=?",
            (task["id"],)
        ).fetchone()

        try:
            policy = json.loads(raw)
        except (ValueError,TypeError):
            return False

        expected = {
            "attempt":current["attempts"],
            "rotations":current["rotations"],
            "stale":current["stale"],
            "digest":current["last_hash"]
        }

        consume_kind = "graph_policy_retry_consumed"

        if (
            isinstance(policy,dict)
            and policy.get("grant_kind") in (
                "graph_protocol_retry_authorized",
                "graph_protocol_v3_retry_authorized",
                "graph_v4_recovery_authorized"
            )
        ):
            grant_kind = policy["grant_kind"]

            expected["grant_kind"] = grant_kind

            consume_kind = {
                "graph_protocol_retry_authorized":
                    "graph_protocol_retry_consumed",
                "graph_protocol_v3_retry_authorized":
                    "graph_protocol_v3_retry_consumed",
                "graph_v4_recovery_authorized":
                    "graph_v4_recovery_consumed"
            }[grant_kind]

            if not c.execute("""
                SELECT 1 FROM events
                WHERE task_id=? AND kind=?
            """,(task["id"],grant_kind)).fetchone():
                return False

        if (
            policy!=expected
            or current["status"]!="running"
            or current["reason"]!="graph_policy_retry"
            or current["desired"]
            or store.value(c,"paused")=="1"
            or store.api_blocked(c,store.clock())
        ):
            return False

        store.put(c,key,"")

        store.event(
            c,task["id"],
            consume_kind,
            "One additional worker session authorized"
        )

        return True
