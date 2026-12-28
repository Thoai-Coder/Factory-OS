"""Run unmodified upstream tests inside a secret-free, offline worker sandbox."""
import json
from pathlib import Path
import tempfile

from ai_factory.runner import bounded_process, sandbox_args


def main():
    results = []
    with tempfile.TemporaryDirectory(prefix="bwrap-upstream-", dir="/tmp") as tmp:
        args = sandbox_args(Path(tmp)) + [
            "--ro-bind", "/run/afos/source", "/run/afos/source",
            "--ro-bind", "/run/afos/build", "/run/afos/build",
            # /etc is intentionally empty: do not import host alternatives or secrets.
            "--dir", "/etc/alternatives",
            "--ro-bind", "/usr/bin/gawk", "/etc/alternatives/awk",
            "--tmpfs", "/var/tmp",
            "--setenv", "BWRAP", "/usr/bin/bwrap",
            "--setenv", "BWRAP_MUST_WORK", "1",
            "--setenv", "G_TEST_SRCDIR", "/run/afos/source",
            "--setenv", "G_TEST_BUILDDIR", "/run/afos/build",
        ]
        commands = [
            ("test-utils", ["/run/afos/build/tests/test-utils"]),
            ("test-run", ["/bin/bash", "/run/afos/source/tests/test-run.sh"]),
            ("test-seccomp", ["/usr/bin/python3", "/run/afos/source/tests/test-seccomp.py"]),
            ("test-specifying-pidns", ["/bin/bash", "/run/afos/source/tests/test-specifying-pidns.sh"]),
            ("test-specifying-userns", ["/bin/bash", "/run/afos/source/tests/test-specifying-userns.sh"]),
        ]
        for name, command in commands:
            rc, output, reason = bounded_process(args + command, timeout=35,
                                                 cancel=lambda: False, limit=24576)
            diagnostic = output.decode(errors="replace")
            status = "PASS" if rc == 0 and not reason else "FAIL"
            if status == "PASS" and "1..0 # SKIP" in diagnostic:
                status = "SKIP"
            result = dict(check=name, status=status, returncode=rc,
                          reason=reason, diagnostic=diagnostic)
            results.append(result)
            print(json.dumps(result), flush=True)
    return int(any(result["status"] == "FAIL" for result in results))


if __name__ == "__main__":
    raise SystemExit(main())
