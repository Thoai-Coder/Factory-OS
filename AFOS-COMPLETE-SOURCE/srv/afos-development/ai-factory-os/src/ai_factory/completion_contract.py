"""Untrusted test observations and the independent verifier receipt format."""

from dataclasses import dataclass
import hashlib
import json
import re


@dataclass(frozen=True, slots=True)
class TrustedVerification:
    """Legacy transport name. Construction confers no authority."""

    task_id: int
    session_id: str
    attempt: int
    candidate_digest: str
    verification_digest: str
    outcome: str
    mode: str
    process_exit: int | None
    expected_tests: int | None
    actual_tests: int | None
    evidence: str
    verifier_id: str
    signature: bytes = b""


def issue_verification(**observations):
    """Build a report. Only the external verifier can sign a real pass."""
    return TrustedVerification(**observations)


def receipt_message(report, policy_key, policy_text):
    """Canonical wire format signed outside the controller and candidate."""
    return _message(report, policy_key, hashlib.sha256(policy_text.encode()).hexdigest())


def _message(report, policy_key, policy_hash):
    return json.dumps({
        "domain": "ai-factory-os/independent-unittest/v1",
        "policy_key": policy_key,
        "policy_sha256": policy_hash,
        "task_id": report.task_id,
        "session_id": report.session_id,
        "attempt": report.attempt,
        "candidate_digest": report.candidate_digest,
        "verification_digest": report.verification_digest,
        "outcome": report.outcome,
        "mode": report.mode,
        "process_exit": report.process_exit,
        "expected_tests": report.expected_tests,
        "actual_tests": report.actual_tests,
        "evidence": report.evidence,
        "verifier_id": report.verifier_id,
    }, sort_keys=True, separators=(",", ":")).encode("ascii")


def _valid_signature(pin, message, signature):
    if (type(pin) is not str or not re.fullmatch("[0-9a-f]{64}", pin)
            or type(signature) is not bytes or len(signature) != 64):
        return False
    try:
        from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except (ImportError, OSError):
        return False
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(pin)).verify(signature, message)
    except (ValueError, InvalidSignature, UnsupportedAlgorithm):
        return False
    return True


def stored_pass_is_valid(row):
    """Check the committed receipt, including after recovery policy consumption."""
    message = row["message"]
    if (type(message) is not bytes or len(message) > 4096
            or row["public_key"] != row["pin"]
            or row["process_exit"] != 0 or row["verification_mode"] != "real"
            or row["candidate_digest"] != row["verification_digest"]
            or row["expected_tests"] != row["actual_tests"]
            or row["evidence"] != f"unittest_passed={row['actual_tests']}"):
        return False
    try:
        signed = json.loads(message)
        key, digest = signed["policy_key"], signed["policy_sha256"]
    except (TypeError, KeyError, ValueError, RecursionError):
        return False
    if (key not in (f"test_acceptance:{row['task_id']}", f"verify_recovery:{row['task_id']}")
            or type(digest) is not str or not re.fullmatch("[0-9a-f]{64}", digest)):
        return False
    report = TrustedVerification(
        row["task_id"], row["session_id"], row["attempt"], row["candidate_digest"],
        row["verification_digest"], "passed", row["verification_mode"], row["process_exit"],
        row["expected_tests"], row["actual_tests"], row["evidence"], row["verifier"],
    )
    return (message == _message(report, key, digest)
            and _valid_signature(row["pin"], message, row["signature"]))


def authenticate(store, conn, report):
    """Resolve pin and acceptance policy exclusively from controller state."""
    pin = store.value(conn, "verification:ed25519")
    if (not re.fullmatch("[0-9a-f]{64}", pin)
            or type(report.signature) is not bytes or len(report.signature) != 64
            or report.attempt < 1 or report.mode != "real" or report.outcome != "passed"
            or report.process_exit != 0 or report.actual_tests != report.expected_tests
            or report.evidence != f"unittest_passed={report.actual_tests}"):
        return None
    key = "verify_recovery:" + str(report.task_id)
    raw = store.value(conn, key)
    if not raw:
        key = "test_acceptance:" + str(report.task_id)
        raw = store.value(conn, key)
    try:
        policy = json.loads(raw)
        if (not isinstance(policy, dict)
                or type(policy.get("expected_tests")) is not int
                or not 1 <= policy["expected_tests"] <= 100000
                or policy["expected_tests"] != report.actual_tests
                or (key.startswith("verify_recovery:")
                    and policy.get("checkpoint") != report.candidate_digest)):
            return None
        message = receipt_message(report, key, raw)
    except (ValueError, TypeError, RecursionError):
        return None
    if not _valid_signature(pin, message, report.signature):
        return None
    return pin, message, report.signature
