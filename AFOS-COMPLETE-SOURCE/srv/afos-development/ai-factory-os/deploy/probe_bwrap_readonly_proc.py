"""Fixed operator diagnostic, never a worker or a sandbox fallback.

Run under the staging unit hardening. CAP_SYS_ADMIN exists only in the new
user namespace, for the fixed child to attempt a fresh read-only proc mount.
The child has no credentials, state, network, or writable host mounts.
"""
import json
import os
from pathlib import Path
import select
import subprocess
import time


CHILD = r'''
import ctypes, errno, json, os, sys
print(json.dumps({'check': 'child_ready', 'uid': os.getuid()}), flush=True)
if sys.stdin.buffer.readline() != b'namespace-verified\n':
    raise SystemExit(2)
libc = ctypes.CDLL(None, use_errno=True)
libc.mount.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p,
                       ctypes.c_ulong, ctypes.c_void_p]
libc.mount.restype = ctypes.c_int
libc.umount2.argtypes = [ctypes.c_char_p, ctypes.c_int]
rc = libc.mount(b'proc', b'/proc', b'proc', 1 | 2 | 4 | 8, None)
err = ctypes.get_errno() if rc else 0
r = {'check': 'bwrap_fresh_readonly_proc', 'mount_returncode': rc,
     'errno': err, 'errno_name': errno.errorcode.get(err, 'OK'), 'passed': False}
if rc == 0:
    r['readonly'] = bool(os.statvfs('/proc').f_flag & os.ST_RDONLY)
    r['uid_map'] = open('/proc/self/uid_map').read().split()
    r['self_exe_visible'] = os.path.exists('/proc/self/exe')
    r['unmount_returncode'] = libc.umount2(b'/proc', 0)
    r['passed'] = r['readonly'] and r['self_exe_visible'] and r['unmount_returncode'] == 0
print(json.dumps(r), flush=True)
raise SystemExit(0 if r['passed'] else 1)
'''


def read_json(fd, timeout=8):
    """Bounded read: info-fd may arrive as several separate writes."""
    deadline = time.monotonic() + timeout
    data = b''
    while len(data) < 8192:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
            raise TimeoutError('diagnostic handshake timed out')
        chunk = os.read(fd, 8192 - len(data))
        if not chunk:
            break
        data += chunk
        try:
            return json.loads(data)
        except json.JSONDecodeError:
            continue
    raise ValueError('incomplete diagnostic JSON')


def proc_mount_metadata(pid):
    """Return allowlisted topology, never raw mountinfo or arbitrary paths.

    MNT_LOCKED is not exposed by mountinfo. This observation cannot prove
    which kernel or LSM check rejects a mount.
    """
    records = []
    for line in Path(f'/proc/{pid}/mountinfo').read_text().splitlines():
        left, right = line.split(' - ', 1)
        fields, filesystem = left.split(), right.split()[0]
        records.append((fields[0], fields[1], fields[3], fields[4], filesystem))
    proc = [r for r in records if r[4] == 'proc']
    protected = ('/proc/sys', '/proc/sysrq-trigger', '/proc/latency_stats',
                 '/proc/acpi', '/proc/timer_stats', '/proc/fs', '/proc/irq')
    return {'proc_mount_count': len(proc),
            'proc_filesystem_root_mount_count': sum(r[2] == '/' for r in proc),
            'proc_direct_child_mount_count': sum(
                r[1] in {p[0] for p in proc} for r in records),
            'protected_paths_mounted': {p: any(r[3] == p for r in records)
                                        for p in protected},
            'locked_mount_flags_observable': False}


def main():
    paths = ('/proc/sys', '/proc/sysrq-trigger', '/proc/latency_stats',
             '/proc/acpi', '/proc/timer_stats', '/proc/fs', '/proc/irq')
    protection = {p: ('readonly' if os.statvfs(p).f_flag & os.ST_RDONLY
                      else 'writable') if Path(p).exists() else 'hidden'
                  for p in paths}
    safe = os.getuid() != 0 and all(v != 'writable' for v in protection.values())
    print(json.dumps({'check': 'controller_hardening', 'uid': os.getuid(),
                      'paths': protection, 'passed': safe}), flush=True)
    if not safe:
        return 2
    print(json.dumps({'check': 'controller_mount_topology',
                      **proc_mount_metadata('self')}), flush=True)
    ns = ('user', 'mnt', 'pid', 'net')
    parent = {n: os.readlink('/proc/self/ns/' + n) for n in ns}
    read_fd, write_fd = os.pipe()
    args = ['/usr/bin/bwrap', '--unshare-all', '--die-with-parent',
            '--new-session', '--clearenv', '--uid', '0', '--gid', '0',
            '--cap-drop', 'ALL', '--cap-add', 'CAP_SYS_ADMIN',
            '--info-fd', str(write_fd)]
    for path in ('/usr', '/bin', '/sbin', '/lib', '/lib64'):
        if Path(path).exists():
            args += ['--ro-bind', path, path]
    args += ['--dev', '/dev', '--tmpfs', '/tmp', '--dir', '/proc',
             '--dir', '/etc', '--chdir', '/tmp',
             '/usr/bin/python3', '-I', '-B', '-c', CHILD]
    process = subprocess.Popen(args, pass_fds=(write_fd,), stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    os.close(write_fd)
    verified = False
    try:
        info = read_json(read_fd)
        # Bubblewrap emits info-fd before releasing the child to write its maps.
        # A message from the executed Python child proves setup has completed.
        ready = read_json(process.stdout.fileno())
        if ready != {'check': 'child_ready', 'uid': 0}:
            raise ValueError('unexpected readiness message')
        print(json.dumps(ready), flush=True)
        pid = int(info['child-pid'])
        mapping = Path(f'/proc/{pid}/uid_map').read_text().split()
        child_ns = {n: os.readlink(f'/proc/{pid}/ns/{n}') for n in ns}
        print(json.dumps({'check': 'child_post_detach_mount_topology',
                          **proc_mount_metadata(pid)}), flush=True)
        verified = (mapping == ['0', str(os.getuid()), '1']
                    and all(child_ns[n] != parent[n] for n in ns))
        print(json.dumps({'check': 'namespace_identity',
                          'uid_map': mapping,
                          'namespaces_distinct': {n: child_ns[n] != parent[n] for n in ns},
                          'passed': verified}), flush=True)
        output, error = process.communicate(
            b'namespace-verified\n' if verified else b'denied\n', timeout=15)
        # Both streams are generated only by this fixed diagnostic and bwrap.
        print(output[-4096:].decode(errors='replace'), end='', flush=True)
        if error:
            print(json.dumps({'diagnostic': error[-2048:].decode(errors='replace')}), flush=True)
        return process.returncode if verified else 2
    except (ValueError, KeyError, OSError, subprocess.TimeoutExpired) as exc:
        process.kill()
        process.communicate(timeout=5)
        print(json.dumps({'check': 'probe_execution', 'passed': False,
                          'reason': type(exc).__name__}), flush=True)
        return 2
    finally:
        os.close(read_fd)


if __name__ == '__main__':
    raise SystemExit(main())
