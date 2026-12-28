"""Bounded diagnostic for private Bubblewrap; no config, state, or secrets.

Run as the staging account in a transient unit with ProcSubset=pid and the
private binary bound over /usr/bin/bwrap. This is not a runtime fallback.
"""
import json
import os
from pathlib import Path
import tempfile

from ai_factory.runner import bounded_process, sandbox_args


def main():
    hidden = ("sys", "sysrq-trigger", "kallsyms", "kcore", "fs", "irq",
              "acpi", "cpuinfo", "meminfo")
    parent = {name: os.readlink('/proc/self/ns/' + name)
              for name in ('pid', 'net', 'user', 'mnt')}
    passed = os.geteuid() != 0 and all(not Path('/proc', p).exists() for p in hidden)
    print(json.dumps({"check": "controller_subset", "uid": os.geteuid(),
                      "passed": passed}), flush=True)
    probe = ("parent = " + repr(parent) + "\nhidden = " + repr(hidden) +
             "\nexpected_uid = " + repr(os.geteuid()) +
             "\nexpected_gid = " + repr(os.getegid()) + "\n") + r'''
import json, os, pathlib, socket
p = pathlib.Path
assert p('/proc/self/exe').exists()
assert all(not p('/proc', name).exists() for name in hidden)
assert all(not p(path).exists() for path in
           ('/root', '/run/afos', '/sys', '/opt', '/etc/shadow'))
namespaces = {name: os.readlink('/proc/self/ns/' + name) for name in parent}
assert all(namespaces[name] != parent[name] for name in parent)
mapping = p('/proc/self/uid_map').read_text().split()
gid_mapping = p('/proc/self/gid_map').read_text().split()
# With --dev, unprivileged bwrap first maps host UID/GID to intermediate
# namespace root for devpts, then creates a second user namespace that maps
# the original nonroot UID/GID to that intermediate root (bubblewrap.c,
# opt_needs_devpts and the final write_uid_gid_map). These are namespace IDs,
# not a mapping to host root. The parent must itself be nonroot.
assert expected_uid != 0 and os.getuid() == os.geteuid() == expected_uid
assert expected_gid != 0 and os.getgid() == os.getegid() == expected_gid
assert mapping == [str(expected_uid), '0', '1'], mapping
assert gid_mapping == [str(expected_gid), '0', '1'], gid_mapping
interfaces = [name for _, name in socket.if_nameindex()]
assert interfaces == ['lo'], interfaces
proc_mounts = [line for line in p('/proc/self/mountinfo').read_text().splitlines()
               if line.split()[4] == '/proc']
assert len(proc_mounts) == 1 and ' - proc ' in proc_mounts[0]
assert 'subset=pid' in proc_mounts[0]
status = dict(line.split(':', 1) for line in p('/proc/self/status').read_text().splitlines()
              if ':' in line)
assert status['NoNewPrivs'].strip() == '1'
assert int(status['CapEff'].strip(), 16) == 0
assert all(int(status[key].strip(), 16) == 0 for key in
           ('CapPrm', 'CapInh', 'CapAmb'))
print(json.dumps({'uid': os.geteuid(), 'gid': os.getegid(),
                  'uid_map': mapping, 'gid_map': gid_mapping,
                  'interfaces': interfaces,
                  'namespace_separation': True, 'process_only_proc': True,
                  'apparmor': p('/proc/self/attr/current').read_text().strip(),
                  'no_new_privs': True, 'effective_capabilities': 0}), flush=True)
'''
    with tempfile.TemporaryDirectory(prefix='private-bwrap-', dir='/tmp') as tmp:
        args = sandbox_args(Path(tmp)) + ['--ro-bind', '/run/afos/codex', '/agent/codex']
        checks = [('worker_isolation', ['/usr/bin/python3', '-c', probe]),
                  ('native_codex_version', ['/agent/codex', '--version']),
                  ('nested_codex_sandbox', ['/agent/codex', 'sandbox', '--', '/usr/bin/true'])]
        for name, command in checks:
            rc, output, reason = bounded_process(args + command, timeout=15,
                                                 cancel=lambda: False, limit=4096)
            ok = rc == 0 and not reason
            print(json.dumps({'check': name, 'passed': ok, 'returncode': rc,
                              'reason': reason, 'diagnostic': output.decode(errors='replace')}),
                  flush=True)
            passed = passed and ok
            if not ok:
                break
    print(json.dumps({'passed': passed, 'network_requests': 0, 'simulated': False}), flush=True)
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
