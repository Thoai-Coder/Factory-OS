"""Operator-only, local staging probe. Never loads credentials or calls APIs.

Run inside the staging unit's mounts and non-root identity, not on the host.
An exit code of zero requires every check to pass.
"""
import json
import os
from pathlib import Path
import tempfile

from ai_factory.runner import bounded_process, sandbox_args


def main():
    # ProtectKernelTunables protects these subtrees, not all of /proc.
    protected = ["/proc/sys", "/proc/sysrq-trigger", "/proc/latency_stats",
                 "/proc/acpi", "/proc/timer_stats", "/proc/fs", "/proc/irq"]
    protections = {path: ("readonly" if os.statvfs(path).f_flag & os.ST_RDONLY
                          else "writable") if Path(path).exists() else "hidden"
                   for path in protected}
    # ProcSubset=pid hides kernel paths entirely; process proc must still work.
    passed = (os.geteuid() != 0 and Path("/proc/self/exe").exists()
              and all(value != "writable" for value in protections.values()))
    print(json.dumps({"check": "controller_kernel_paths_protected", "uid": os.geteuid(),
                      "paths": protections, "passed": passed}), flush=True)
    namespaces = {name: os.readlink('/proc/self/ns/' + name)
                  for name in ('pid', 'net', 'user', 'mnt')}
    probe = "controller_namespaces = " + repr(namespaces) + "\n" + """
import json
import os, pathlib, socket
assert pathlib.Path('/proc/self/exe').exists()
for path in ('/root', '/run/afos', '/sys', '/opt', '/etc/shadow'):
    assert not pathlib.Path(path).exists(), path
worker_namespaces = {name: os.readlink('/proc/self/ns/' + name)
                     for name in controller_namespaces}
assert all(worker_namespaces[name] != parent
           for name, parent in controller_namespaces.items()), worker_namespaces
# Observation only: sandbox_args currently creates a fresh proc mount without
# explicitly remounting /proc/sys read-only. Do not claim that protection.
print(json.dumps({'worker_proc_sys_readonly': bool(os.statvfs('/proc/sys').f_flag & os.ST_RDONLY),
                  'namespace_separation': True}), flush=True)
s = socket.socket()
s.bind(('127.0.0.1', 0))
s.close()
# The namespace has no external interface/route. No packets are sent.
interfaces = {line.split(':', 1)[0].strip()
              for line in pathlib.Path('/proc/net/dev').read_text().splitlines()[2:]}
assert interfaces == {'lo'}, interfaces
"""
    with tempfile.TemporaryDirectory(prefix="sandbox-probe-", dir="/run/afos/state") as tmp:
        args = sandbox_args(Path(tmp)) + ["--ro-bind", "/run/afos/codex", "/agent/codex"]
        checks = [("worker_isolation", ["/usr/bin/python3", "-c", probe]),
                  ("native_codex_version", ["/agent/codex", "--version"]),
                  ("nested_codex_sandbox", ["/agent/codex", "sandbox", "--", "/usr/bin/true"])]
        for name, command in checks:
            rc, output, reason = bounded_process(args + command, timeout=15,
                                                 cancel=lambda: False, limit=4096)
            ok = rc == 0 and not reason
            passed = passed and ok
            print(json.dumps({"check": name, "passed": ok, "returncode": rc,
                              "reason": reason, "diagnostic": output.decode(errors="replace")}),
                  flush=True)
    print(json.dumps({"passed": passed, "network_requests": 0, "simulated": False}), flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
