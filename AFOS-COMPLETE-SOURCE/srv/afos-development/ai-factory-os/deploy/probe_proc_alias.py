"""Operator-only probe of a nonrecursive, readonly proc alias.

Run with staging hardening in a bounded transient unit, no credentials/state.
Checks metadata only before running the fixed local isolation/native probe.
The alias is never bound into a worker; workers still mount fresh proc.
"""
import json
import os
from pathlib import Path
import runpy
import stat


def metadata(path):
    value = os.stat(path)
    return {
        "device": value.st_dev, "inode": value.st_ino,
        "mode": stat.S_IMODE(value.st_mode), "type": stat.S_IFMT(value.st_mode),
        "uid": value.st_uid, "gid": value.st_gid,
        "readonly": bool(os.statvfs(path).f_flag & os.ST_RDONLY),
        "readable": os.access(path, os.R_OK),
        "searchable": os.access(path, os.X_OK),
    }


def main():
    alias = Path('/run/afos/proc')
    paths = {'/proc'}
    # Every mounted child, including masks inherited from the host, must have
    # the same backing inode and permissions. Any unknown mask fails closed.
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        path = line.split()[4]
        if path.startswith('/proc/'):
            if '\\' in path:
                raise RuntimeError('escaped_proc_mount_unsupported')
            paths.add(path)
    paths.update('/proc/' + name for name in (
        'sys', 'sysrq-trigger', 'latency_stats', 'acpi', 'timer_stats', 'fs', 'irq'))
    results = []
    passed = os.geteuid() != 0
    for canonical in sorted(paths):
        other = alias / canonical.removeprefix('/proc').lstrip('/')
        try:
            original, candidate = metadata(canonical), metadata(other)
            same = all(original[key] == candidate[key] for key in original
                       if key != 'readonly')
            ok = same and candidate['readonly']
            results.append({'path': canonical, 'same_metadata': same,
                            'differences': {key: {'protected': original[key],
                                                  'alias': candidate[key]}
                                            for key in original
                                            if original[key] != candidate[key]},
                            'alias_readonly': candidate['readonly'], 'passed': ok})
        except FileNotFoundError:
            ok = not os.path.lexists(canonical) and not os.path.lexists(other)
            results.append({'path': canonical, 'both_absent': ok, 'passed': ok})
        except PermissionError:
            ok = False
            results.append({'path': canonical, 'passed': False,
                            'reason': 'metadata_inaccessible'})
        passed = passed and ok
    print(json.dumps({'check': 'proc_alias_protection_equivalence',
                      'paths': results, 'passed': passed}), flush=True)
    if not passed:
        return 1
    runpy.run_path('/run/afos/probe_staging_sandbox.py', run_name='__main__')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
