"""Offline verification of isolated patch candidates."""

import os
import re
from pathlib import Path

from .runner import bounded_process, sandbox_args
from .workspace import inventory
from .verifier_feedback import build_feedback
from .feedback_store import normalize_report


def verification_passed(rc, output, reason, expected_tests):
    if type(expected_tests) is not int or expected_tests < 1:
        return False

    if rc != 0 or reason:
        return False

    counts = re.findall(
        rb"^Ran ([0-9]+) tests? in ",
        output,
        re.MULTILINE,
    )

    if len(counts) != 1:
        return False

    if int(counts[0]) != expected_tests:
        return False

    if not output.rstrip().endswith(b"\nOK"):
        return False

    forbidden = (
        b" ... skipped ",
        b" ... expected failure",
        b" ... unexpected success",
        b"FAILED (",
    )

    return not any(
        marker in output for marker in forbidden
    )


class IndependentPatchVerifier:

    def __init__(
        self,
        *,
        expected_tests,
        may_continue,
        timeout=90,
    ):
        if type(expected_tests) is not int or expected_tests < 1:
            raise ValueError("invalid_expected_tests")

        if type(timeout) is not int or not 1 <= timeout <= 150:
            raise ValueError("invalid_verifier_timeout")

        self.expected_tests = expected_tests
        self.may_continue = may_continue
        self.timeout = timeout
        self.last_feedback = None

    def __call__(self, candidate):
        self.last_feedback = None

        if os.geteuid() == 0:
            raise ValueError("patch_root_execution_denied")

        if not self.may_continue():
            return False, "operator_stop"

        candidate = Path(candidate).resolve(strict=True)

        before = inventory(candidate)

        args = sandbox_args(
            candidate,
            writable=False,
        ) + [
            "/usr/bin/python3",
            "-I",
            "-B",
            "-c",
            (
                "import sys, unittest; "
                "sys.path[:0]=['/work/src', '/work']; "
                "unittest.main(module=None, "
                "argv=['unittest', 'discover', "
                "'-s', 'tests', '-v'])"
            ),
        ]

        rc, output, reason = bounded_process(
            args,
            timeout=self.timeout,
            cancel=lambda: not self.may_continue(),
            limit=131072,
        )

        if inventory(candidate) != before:
            return False, "verification_mutated_workspace"

        if not self.may_continue():
            return False, "operator_stop"

        if verification_passed(
            rc,
            output,
            reason,
            self.expected_tests,
        ):
            return (
                True,
                "unittest_passed=" + str(self.expected_tests),
            )

        report = build_feedback(
            output,
            rc=rc,
            reason=reason or "",
            expected=self.expected_tests,
        )

        self.last_feedback = normalize_report(report)

        return False, "verification_failed"
