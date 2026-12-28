"""Bounded operator diagnostic; run only inside the hardened staging unit.

No credentials, application database, network or service configuration are used.
The mount exists only in a new user/mount/PID namespace and dies with its child.
"""
import json
import os
from pathlib import Path
import subprocess
import tempfile


CHILD = r'''
import ctypes
import errno
import json
import os
from pathlib import Path
import sys

parent_uid = int(sys.argv[2])
parent_ns = json.loads(sys.argv[3])
namespaces = {name: os.readlink('/proc/self/ns/' + name) for name in parent_ns}
mapping = Path('/proc/self/uid_map').read_text().split()
isolated = (os.geteuid() == 0 and mapping == ['0', str(parent_uid), '1']
            and all(namespaces[name] != parent_ns[name] for name in parent_ns))
if not isolated:
    print(json.dumps({'check': 'namespace_identity', 'passed': False}), flush=True)
    raise SystemExit(2)
libc = ctypes.CDLL(None, use_errno=True)
libc.mount.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p,
                       ctypes.c_ulong, ctypes.c_void_p]
libc.mount.restype = ctypes.c_int
libc.umount2.argtypes = [ctypes.c_char_p, ctypes.c_int]
libc.umount2.restype = ctypes.c_int
target = os.fsencode(sys.argv[1])
# MS_RDONLY | MS_NOSUID | MS_NODEV | MS_NOEXEC, unlike Bubblewrap's RW proc.
rc = libc.mount(b'proc', target, b'proc', 1 | 2 | 4 | 8, None)
error = ctypes.get_errno() if rc else 0
result = {'check': 'fresh_readonly_proc', 'namespace_identity_passed': isolated,
          'uid_map': [int(value) for value in mapping], 'mount_returncode': rc,
          'errno': error, 'errno_name': errno.errorcode.get(error, 'OK'),
          'passed': False}
if rc == 0:
    result['readonly'] = bool(os.statvfs(sys.argv[1]).f_flag & os.ST_RDONLY)
    result['self_exe_visible'] = Path(sys.argv[1], 'self/exe').exists()
    result['unmount_returncode'] = libc.umount2(target, 0)
    result['passed'] = (result['readonly'] and result['self_exe_visible']
                        and result['unmount_returncode'] == 0)
print(json.dumps(result), flush=True)
raise SystemExit(0 if result['passed'] else 1)
'''


def main():
    protected = ('/proc/sys', '/proc/sysrq-trigger', '/proc/latency_stats',
                 '/proc/acpi', '/proc/timer_stats', '/proc/fs', '/proc/irq')
    protection = {path: ('readonly' if os.statvfs(path).f_flag & os.ST_RDONLY
                         else 'writable') if Path(path).exists() else 'hidden'
                  for path in protected}
    safe = (os.getuid() != 0 and Path('/run/afos/state').is_dir()
            and all(value != 'writable' for value in protection.values()))
    print(json.dumps({'check': 'controller_hardening', 'uid': os.getuid(),
                      'kernel': os.uname().release, 'paths': protection,
                      'passed': safe}), flush=True)
    if not safe:
        return 2
    namespaces = {name: os.readlink('/proc/self/ns/' + name)
                  for name in ('user', 'mnt', 'pid')}
    with tempfile.TemporaryDirectory(prefix='readonly-proc-',
                                     dir='/run/afos/state') as target:
        try:
            result = subprocess.run(
                ['/usr/bin/unshare', '--user', '--map-root-user', '--mount',
                 '--pid', '--fork', '/usr/bin/python3', '-I', '-B', '-c', CHILD,
                 target, str(os.getuid()), json.dumps(namespaces)],
                capture_output=True, text=True, timeout=15, check=False)
        except subprocess.TimeoutExpired:
            print(json.dumps({'check': 'fresh_readonly_proc', 'passed': False,
                              'reason': 'timeout'}), flush=True)
            return 1
        print(result.stdout[-4096:], end='', flush=True)
        if result.stderr:
            print(json.dumps({'diagnostic': result.stderr[-2048:]}), flush=True)
        return result.returncode


if __name__ == '__main__':
    raise SystemExit(main())
