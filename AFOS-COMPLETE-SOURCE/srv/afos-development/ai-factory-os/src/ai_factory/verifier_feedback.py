"""Bounded, untrusted verification metadata for repair workers."""

import hashlib
import json
import re

MAX_INPUT = 65536
MAX_FEEDBACK = 4096
MAX_FAILURES = 8

EXCEPTIONS = {
    "AssertionError": "assertion",
    "SyntaxError": "syntax",
    "IndentationError": "syntax",
    "NameError": "runtime",
    "AttributeError": "runtime",
    "TypeError": "runtime",
    "ValueError": "runtime",
    "KeyError": "runtime",
    "IndexError": "runtime",
    "ZeroDivisionError": "runtime",
    "RuntimeError": "runtime",
    "ImportError": "dependency",
    "ModuleNotFoundError": "dependency",
    "PermissionError": "environment",
    "FileNotFoundError": "environment",
    "TimeoutError": "environment",
}

HEADER = re.compile(
    r"^(FAIL|ERROR): "
    r"([A-Za-z_][A-Za-z0-9_.]{0,159})"
    r"(?: \(([A-Za-z_][A-Za-z0-9_.]{0,159})\))?$"
)

FRAME = re.compile(
    r'^\s*File "/work/'
    r'((?:src|tests)/[A-Za-z0-9_./-]{1,180}\.py)",'
    r' line ([1-9][0-9]{0,6})(?:,.*)?$'
)

EXCEPTION = re.compile(
    r"^([A-Za-z_][A-Za-z0-9_]{0,63})(?::.*)?$"
)


def build_feedback(output, *, rc=1, reason="", expected=None):
    """Extract metadata only; never retain arbitrary exception messages."""
    if not isinstance(output, bytes):
        raise TypeError("feedback_requires_bytes")

    text = output[-MAX_INPUT:].decode("utf-8", "replace")
    lines = text.splitlines()

    counts = re.findall(
        r"^Ran ([0-9]{1,7}) tests?\b",
        text,
        re.MULTILINE
    )

    actual = int(counts[-1]) if counts else None

    report = {
        "version": 1,
        "category": "verification_failed",
        "tests_run": actual,
        "expected_tests": (
            expected if type(expected) is int else None
        ),
        "failures": [],
    }

    if reason:
        report["category"] = (
            reason if reason in {
                "timeout", "cancelled", "interrupted",
                "output_limit", "operator_stop"
            } else "verifier_interrupted"
        )

    elif expected is not None and actual != expected:
        report["category"] = "test_count_mismatch"

    elif rc and actual is None:
        report["category"] = "verifier_execution_failed"

    current = None

    for line in lines:
        match = HEADER.fullmatch(line)

        if match:
            if len(report["failures"]) >= MAX_FAILURES:
                break

            current = {
                "kind": match.group(1),
                "test": match.group(3) or match.group(2),
                "exception": "unknown",
                "category": "unknown",
            }

            report["failures"].append(current)
            continue

        if current is None:
            continue

        frame = FRAME.fullmatch(line)

        if frame:
            path = frame.group(1)

            if ".." not in path.split("/"):
                current["file"] = path
                current["line"] = int(frame.group(2))

        exc = EXCEPTION.fullmatch(line)

        if exc and exc.group(1) in EXCEPTIONS:
            name = exc.group(1)
            current["exception"] = name
            current["category"] = EXCEPTIONS[name]

    if report["failures"] and not reason:
        categories = {
            item["category"]
            for item in report["failures"]
        }

        if len(categories) == 1:
            report["category"] = next(iter(categories))
        else:
            report["category"] = "mixed_test_failures"

    while len(json.dumps(report).encode("utf-8")) > MAX_FEEDBACK - 100:
        if not report["failures"]:
            raise ValueError("feedback_budget_exceeded")
        report["failures"].pop()

    canonical = json.dumps(
        report,
        sort_keys=True,
        separators=(",", ":")
    )

    report["fingerprint"] = hashlib.sha256(
        canonical.encode("utf-8")
    ).hexdigest()

    return report
