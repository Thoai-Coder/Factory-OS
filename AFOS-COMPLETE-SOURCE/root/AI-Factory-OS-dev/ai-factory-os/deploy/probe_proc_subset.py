"""Operator-only bounded diagnostic; no worker, credentials, or API access.

Run as afos-staging with all staging hardening plus ProcSubset=pid and
PrivateNetwork. Namespace capabilities are used only by this fixed probe.
No runtime fallback or host proc alias is implemented here.
"""
import ctypes
import errno
import json
import os
from pathlib import Path
import tempfile


def emit(check, **fields):
    print(json.dumps({"check": check, **fields}), flush=True)


def main():
    libc = ctypes.CDLL(None, use_errno=True)
    libc.unshare.argtypes = [ctypes.c_int]
    libc.mount.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p,
                           ctypes.c_ulong, ctypes.c_char_p]

    def call(name, *args):
        if getattr(libc, name)(*args) != 0:
            number = ctypes.get_errno()
            emit(name, passed=False, errno=number,
                 errno_name=errno.errorcode.get(number, "UNKNOWN"))
            raise SystemExit(2)

    paths = ("sys", "sysrq-trigger", "kallsyms", "kcore", "fs", "irq",
             "acpi", "latency_stats", "timer_stats", "cpuinfo", "meminfo")
    hidden = {p: not os.path.lexists("/proc/" + p) for p in paths}
    uid, gid = os.getuid(), os.getgid()
    safe = uid != 0 and all(hidden.values())
    emit("controller_subset", uid=uid, kernel_paths_hidden=hidden, passed=safe)
    if not safe:
        return 2
    namespaces = ("user", "mnt", "pid", "net")
    original = {n: os.readlink("/proc/self/ns/" + n) for n in namespaces}
    call("unshare", 0x10000000)  # CLONE_NEWUSER
    emit("userns_identity", uid=os.getuid(), gid=os.getgid(),
         dumpable=libc.prctl(3, 0, 0, 0, 0),
         proc_owner=Path("/proc/self").stat().st_uid,
         apparmor=Path("/proc/self/attr/current").read_text().strip())
    # Match Bubblewrap's mapping order before considering any other change.
    for name, value in (("uid_map", f"0 {uid} 1\n"),
                        ("setgroups", "deny\n"),
                        ("gid_map", f"0 {gid} 1\n")):
        try:
            Path("/proc/self", name).write_text(value)
        except OSError as exc:
            emit("mapping", passed=False, file=name, errno=exc.errno,
                 errno_name=errno.errorcode.get(exc.errno, "UNKNOWN"))
            return 2
    emit("mapping", passed=True)
    call("unshare", 0x00020000 | 0x20000000 | 0x40000000)  # mnt, pid, net
    call("mount", None, b"/", None, (1 << 14) | (1 << 18), None)
    target = tempfile.mkdtemp(prefix="afos-subset-")
    child = os.fork()
    if child:
        _, status = os.waitpid(child, 0)
        os.rmdir(target)
        return os.waitstatus_to_exitcode(status)
    try:
        call("mount", b"proc", os.fsencode(target), b"proc", 1 | 2 | 4 | 8,
             b"subset=pid")  # readonly, nosuid, nodev, noexec
        fresh = Path(target)
        hidden = {p: not os.path.lexists(fresh / p) for p in paths}
        distinct = {n: os.readlink(fresh / "self/ns" / n) != original[n]
                    for n in namespaces}
        mapping = (fresh / "self/uid_map").read_text().split()
        readonly = bool(os.statvfs(target).f_flag & os.ST_RDONLY)
        passed = (os.getpid() == 1 and os.getuid() == 0 and readonly
                  and all(hidden.values()) and all(distinct.values())
                  and mapping == ["0", str(uid), "1"]
                  and os.path.samefile(fresh / "self/exe", "/usr/bin/python3"))
        emit("fresh_proc_subset", pid=os.getpid(), uid=os.getuid(),
             uid_map=mapping, readonly=readonly, kernel_paths_hidden=hidden,
             namespaces_distinct=distinct, passed=passed)
        os._exit(0 if passed else 2)
    except BaseException as exc:
        emit("probe_child", passed=False, exception_type=type(exc).__name__)
        os._exit(2)


if __name__ == "__main__":
    raise SystemExit(main())
