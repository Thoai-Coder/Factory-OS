"""Ephemeral test-only signer. No host key, service or candidate code."""
from dataclasses import replace
import json

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from ai_factory.completion_contract import receipt_message


def sign_fixture(store, report):
    key = Ed25519PrivateKey.generate()
    policy = "test_acceptance:" + str(report.task_id)
    raw = store.setting(policy) or json.dumps({
        "baseline_digest": "b" * 64, "allowed_paths": ["src/value.py"],
        "expected_tests": 3,
    })
    with store.tx() as conn:
        store.put(conn, "verification:ed25519", key.public_key().public_bytes_raw().hex())
        store.put(conn, policy, raw)
    return replace(report, signature=key.sign(receipt_message(report, policy, raw)))


def finalize_fixture(store, report):
    store.session_end(
        report.task_id, report.session_id, "verified", report.candidate_digest,
        report.evidence, completion={
            "process_exit": 0, "execution_status": "completed",
            "verification_status": "passed", "evidence": report.evidence,
            "verifier": report.verifier_id, "trusted_verification": report,
        },
        finalize={"summary": "offline fixture", "tests": {}},
    )
    return store.completion(report.task_id)["status"]
