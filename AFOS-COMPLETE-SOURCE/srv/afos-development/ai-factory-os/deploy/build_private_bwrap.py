#!/usr/bin/env python3
"""Operator-only offline builder; never installs packages or edits host bwrap.

Inputs must already be cached. Build and artifact directories must be new and
inside this repository's .staging directory. Compilation runs as afos-staging
in a bounded systemd unit. The final binary is copied only after that unit exits.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import pwd
import stat
import subprocess
import tarfile


INPUTS = {
    "bubblewrap-v0.9.0.tar.gz": "f434c7b6534445e3d39183d69460c274a23e33747204de3f27e89051208c4ef1",
    "libcap-dev_1%3a2.66-5ubuntu2.4_amd64.deb": "07f2462867569a2119a2ad0f1593232663f2d1612b791c230d22a8d73a15abee",
    "libpkgconf3_1.8.1-2build1_amd64.deb": "fc3a57e8f931ec06cb7c51acc56878f1fec247ff02a7adcab26905c2faeb2792",
    "meson_1.3.2-1ubuntu1_all.deb": "5a9ab497255cc51f97866c359fc5cc75a1be4890ad376e471ca45d76bbea4803",
    "ninja-build_1.11.1-2_amd64.deb": "6a17f76a0f75586f1292f6c61a9b07fd0dec963baf6a102b17673f601c6b323a",
    "pkgconf-bin_1.8.1-2build1_amd64.deb": "7a812f05ee1610154b433e2ad54f6e4163fcbb306b9fb31afe959afb2e5e1545",
}
PATCH_SHA256 = "77b34cd64f20acc6673de5d482c2455b8e1c8efe9fdfb2b8c3291a0b53f01b39"
PREVIOUS_BINARY = "3c0f737d6089406c0376019d9d96649df2bba15344e61b79f1102cf46fe79aca"
HOST_FILES = (Path('/usr/bin/bwrap'), Path('/etc/apparmor.d/ai-factory-bwrap'))


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def private_destination(path, staging):
    path = path.absolute()
    if not path.is_relative_to(staging) or path == staging:
        raise ValueError('destination must be inside repository .staging')
    # Reject symlink ancestors, including a nonexistent final destination.
    if path != path.resolve():
        raise ValueError('symlink destination refused')
    if path.exists():
        raise ValueError('destination must be new')
    for parent in path.parents:
        if parent.exists():
            meta = parent.stat()
            if meta.st_uid != 0 or meta.st_mode & 0o022:
                raise ValueError('destination ancestors must be root-owned and not writable by others')
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--build', type=Path, required=True)
    parser.add_argument('--artifact', type=Path, required=True)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('operator root required to set up nonroot build unit')
    repo = Path(__file__).resolve().parent.parent
    staging = repo / '.staging'
    build = private_destination(args.build, staging)
    artifact = private_destination(args.artifact, staging)
    if build.is_relative_to(artifact) or artifact.is_relative_to(build):
        parser.error('build and artifact directories must be separate')
    patch = repo / 'deploy/bubblewrap-proc-pid.patch'
    if digest(patch) != PATCH_SHA256:
        parser.error('patch hash mismatch')
    cache = args.cache.resolve(strict=True)
    if not cache.is_relative_to(staging):
        parser.error('cache must be inside repository .staging')
    for name, expected in INPUTS.items():
        item = cache / name
        if item.is_symlink() or not item.is_file() or digest(item) != expected:
            parser.error('cached input hash/type mismatch: ' + name)
    host_before = {str(p): digest(p) for p in HOST_FILES}
    account = pwd.getpwnam('afos-staging')
    if not account.pw_uid or not account.pw_gid:
        parser.error('build account must be nonroot')
    build.mkdir(mode=0o755, parents=True, exist_ok=False)
    deps = build / 'deps'
    deps.mkdir()
    # Pinned packages are extracted only; no maintainer scripts/global install.
    for name in INPUTS:
        if name.endswith('.deb'):
            subprocess.run(['dpkg-deb', '--extract', str(cache / name), str(deps)], check=True)
    with tarfile.open(cache / 'bubblewrap-v0.9.0.tar.gz') as archive:
        archive.extractall(build, filter='data')
    source = build / 'bubblewrap-0.9.0'
    subprocess.run(['patch', '--batch', '--fuzz=0', '-p1', '-i', str(patch)],
                   cwd=source, check=True)
    output = build / 'output'
    output.mkdir(mode=0o755)
    os.chown(output, account.pw_uid, account.pw_gid)
    unit = 'afos-bwrap-build-' + datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')
    properties = [
        'User=afos-staging', 'Group=afos-staging',
        'TemporaryFileSystem=/run/afos:ro',
        f'BindReadOnlyPaths={source}:/run/afos/source',
        f'BindReadOnlyPaths={deps}:/run/afos/deps',
        f'BindReadOnlyPaths={repo}/deploy/build_private_bwrap.sh:/run/afos/build.sh',
        f'BindPaths={output}:/run/afos/output',
        'ReadWritePaths=/run/afos/output', 'WorkingDirectory=/tmp',
        'NoNewPrivileges=yes', 'ProtectSystem=strict', 'ProtectHome=yes',
        'PrivateTmp=yes', 'PrivateNetwork=yes', 'RestrictSUIDSGID=yes',
        'ProtectKernelTunables=yes', 'ProtectKernelModules=yes',
        'ProtectControlGroups=yes', 'ProcSubset=pid', 'KillMode=control-group',
        'UMask=0022', 'CPUQuota=200%', 'MemoryMax=2G', 'TasksMax=128',
        'RuntimeMaxSec=180', 'TimeoutStopSec=10',
        'Environment=PYTHONDONTWRITEBYTECODE=1',
    ]
    command = ['systemd-run', '--quiet', '--wait', '--pipe', '--collect', '--unit', unit]
    for prop in properties:
        command += ['--property', prop]
    command += ['/bin/sh', '/run/afos/build.sh']
    timed_out = False
    with (build / 'build.log').open('x') as log:
        try:
            result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=220)
            returncode = result.returncode
        except subprocess.TimeoutExpired:
            timed_out = True
            returncode = 124
        finally:
            # --wait covers normal completion; explicitly stop on client timeout.
            if timed_out:
                subprocess.run(['systemctl', 'stop', unit], check=True, timeout=30,
                               stdout=log, stderr=subprocess.STDOUT)
    record = {'unit': unit, 'properties': properties, 'returncode': returncode,
              'timed_out': timed_out,
              'source_url': 'https://github.com/containers/bubblewrap/archive/refs/tags/v0.9.0.tar.gz',
              'inputs_sha256': INPUTS, 'patch_sha256': PATCH_SHA256,
              'build_script_sha256': digest(repo / 'deploy/build_private_bwrap.sh'),
              'host_before': host_before,
              'host_after': {str(p): digest(p) for p in HOST_FILES},
              'network_requests': 0, 'simulated': False}
    if not returncode and record['host_before'] == record['host_after']:
        # Stop untrusted build processes before copying. No-follow every source
        # component relative to the trusted root-owned build directory.
        parent_fd = os.open(build, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for part in ('output', 'build'):
                child_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                   dir_fd=parent_fd)
                os.close(parent_fd)
                parent_fd = child_fd
            fd = os.open('bwrap', os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent_fd)
            with os.fdopen(fd, 'rb') as stream:
                meta = os.fstat(stream.fileno())
                if not stat.S_ISREG(meta.st_mode) or not 0 < meta.st_size < 10_000_000:
                    raise ValueError('invalid build output')
                data = stream.read(10_000_000)
        finally:
            os.close(parent_fd)
        record['binary_sha256'] = hashlib.sha256(data).hexdigest()
        record['matches_previous_build'] = record['binary_sha256'] == PREVIOUS_BINARY
        artifact.mkdir(mode=0o755, parents=True, exist_ok=False)
        with (artifact / 'bwrap').open('xb') as stream:
            stream.write(data)
        os.chmod(artifact / 'bwrap', 0o755)
        record['artifact'] = str(artifact / 'bwrap')
        (artifact / 'provenance.json').write_text(json.dumps(record, indent=2) + '\n')
    (build / 'result.json').write_text(json.dumps(record, indent=2) + '\n')
    print(json.dumps(record, indent=2))
    return 0 if 'artifact' in record else 1


if __name__ == '__main__':
    raise SystemExit(main())
