"""Local evidence only. Never instantiate a provider or contact Telegram here."""
import os
from pathlib import Path
import socket
import stat
import tempfile

from . import __version__
from .config import secret_metadata_safe
from .runner import CodexRunner, bounded_process, sandbox_args


# Only fixed, local preflight codes are safe to expose. Never forward raw
# exceptions: executable paths or subprocess errors can contain private data.
_PREFLIGHT_REASONS = frozenset({
    "linux_isolation_unavailable",
    "sandboxed_codex_unavailable",
    "codex_tool_sandbox_unavailable",
})


def doctor(cfg, store):
    checks=[]
    def check(name,status,reason):
        checks.append({"name":name,"status":status,"reason":reason})

    check("live_mode","PASS" if cfg.mode in ("orimise","xpiki","nghimmo") else "SKIP",
          "live_configured" if cfg.mode in ("orimise","xpiki","nghimmo") else "mock_configuration_only")
    check("non_root","PASS" if os.geteuid()!=0 else "FAIL",
          "non_root_account" if os.geteuid()!=0 else "live_requires_non_root")
    try:
        with tempfile.TemporaryDirectory(prefix="af-probe-",dir=store.root) as folder:
            sock=socket.socket(socket.AF_UNIX)
            try:
                sock.bind(str(Path(folder)/"gateway.sock"))
            finally:
                sock.close()
        check("unix_socket","PASS","bound_local_socket")
    except OSError:
        check("unix_socket","FAIL","unix_socket_unavailable")
    with tempfile.TemporaryDirectory(prefix=".probe-",dir=store.root) as folder:
        try:
            rc,_,why=bounded_process(sandbox_args(Path(folder))+["/usr/bin/true"],
                                     timeout=10,cancel=lambda:False,limit=4096)
            check("bubblewrap","FAIL" if rc or why else "PASS",
                  "linux_isolation_unavailable" if rc or why else "unshare_all_succeeded")
        except (OSError,ValueError):
            check("bubblewrap","FAIL","linux_isolation_unavailable")
        if cfg.engine=="codex":
            try:
                runner=CodexRunner(cfg,store,None)
                runner.preflight(Path(folder))
                check("sandboxed_codex","PASS","native_version_tool_sandbox_and_isolation_probe_passed")
            except (OSError,ValueError) as exc:
                reason = "native_codex_or_isolation_unavailable"
                if (isinstance(exc, ValueError) and len(exc.args) == 1
                        and type(exc.args[0]) is str and exc.args[0] in _PREFLIGHT_REASONS):
                    reason = exc.args[0]
                check("sandboxed_codex","FAIL",reason)
        else:
            check("sandboxed_codex","SKIP","mock_engine_no_cli_acceptance")
    for name,path in ((("xpiki_secret_permissions" if cfg.mode=="xpiki" else "nghimmo_secret_permissions" if cfg.mode=="nghimmo" else "orimise_secret_permissions"),cfg.key_file),
                      ("telegram_secret_permissions",cfg.telegram_token_file)):
        if not path:
            check(name,"SKIP","not_configured")
            continue
        try:
            meta=Path(path).lstat()
            safe=secret_metadata_safe(path, meta)
            check(name,"PASS" if safe else "FAIL","safe_secret_metadata" if safe else "unsafe_secret_metadata")
        except OSError:
            check(name,"FAIL","secret_file_unavailable")
    ready=cfg.mode in ("orimise","xpiki","nghimmo") and all(c["status"]=="PASS" for c in checks
        if c["name"]!="telegram_secret_permissions")
    return {"version":__version__,"mode":cfg.mode,"checks":checks,
            "ready_for_bounded_live_probe":ready,"network_requests":0,
            "live_acceptance":"NOT_RUN"}


def health(cfg,store,*,max_heartbeat_age=60):
    now=store.clock()
    runs=store.read("SELECT * FROM controller_runs ORDER BY started DESC,rowid DESC LIMIT 1")
    run=runs[0] if runs else None
    supervisors=store.read("SELECT * FROM supervision WHERE id=1")
    supervision=supervisors[0] if supervisors else None
    age=max(0,now-run["last_heartbeat"]) if run else None
    # Future timestamps also fail health instead of masking a backwards clock.
    alive=bool(run and run["status"]=="running" and 0<=now-run["last_heartbeat"]<=max_heartbeat_age)
    integrity=store.read("PRAGMA quick_check")==[{"quick_check":"ok"}]
    outbox=store.read("SELECT count(*) AS count FROM outbox WHERE sent IS NULL AND dead=1")[0]["count"]
    ambiguous=store.read("SELECT count(*) AS count FROM api_requests WHERE status IN ('reserved','ambiguous')")[0]["count"]
    with store.tx() as c:
        gate=store.api_blocked(c,now)
    issues=[]
    if not integrity: issues.append("database_integrity")
    if not alive: issues.append("controller_not_running_or_stale")
    if store.setting("disk_blocked")=="1": issues.append("disk_blocked")
    if store.setting("observer_error"): issues.append("observer_error")
    if outbox: issues.append("telegram_delivery_exhausted")
    if gate: issues.append("api_gate")
    if store.setting("paused")=="1": issues.append("queue_paused")
    if supervision and supervision["status"] in ("exhausted","failed"):
        issues.append("supervisor_"+supervision["status"])
    continuity="NOT_RUN"
    if run:
        continuity="IN_PROGRESS"
        if (run["once_only"] or run["status"] in ("failed","interrupted")
                or run["max_heartbeat_gap_seconds"]>max_heartbeat_age
                or (run["status"]=="running" and not alive)):
            continuity="FAIL"
        elif run["elapsed_seconds"]>=86400 and run["ticks"]>=2:
            continuity="PASS"
        elif run["status"]!="running":
            continuity="INSUFFICIENT_DURATION"
    return {"healthy":not issues,"issues":issues,"mode":cfg.mode,
            "database_integrity":"PASS" if integrity else "FAIL",
            "heartbeat_age_seconds":age,"run":run,"api_gate":gate,
            "supervision":supervision,"controller_start_limit":cfg.max_controller_starts,
            "ambiguous_or_pending_requests":ambiguous,"dead_notifications":outbox,
            "continuous_controller_24h":{"status":continuity,"required_seconds":86400,
                "scope":"single_local_process_only","simulation":not run or run["mode"]=="mock"},
            "ssh_disconnect_acceptance":"NOT_RUN","production_acceptance":"NOT_RUN"}
