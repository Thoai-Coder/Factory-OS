"""Bounded direct patch orchestration.

No provider credentials, network calls, budget grants,
workspace promotion or database modifications.
"""

import os

from .failure_classifier import classify_failure
from .direct_patch import prepare_patch
from .patch_transaction import verify_patch_candidate
from .patch_verifier import IndependentPatchVerifier
from .workspace import inventory


class DirectPatchWorker:

    def __init__(
        self,
        *,
        max_attempts=2,
    ):
        if (
            type(max_attempts) is not int
            or not 1 <= max_attempts <= 3
        ):
            raise ValueError("invalid_patch_attempt_limit")

        self.max_attempts = max_attempts

    def run(
        self,
        workspace,
        *,
        reason,
        feedback,
        allowed_paths,
        expected_inventory,
        expected_tests,
        candidate_parent,
        propose,
        may_continue,
        budget_available,
        register_patch=None,
    ):
        if os.geteuid() == 0:
            raise ValueError("patch_root_execution_denied")

        attempts = 0
        seen = set()

        def result(status, reason, candidate=None):
            return {
                "status": status,
                "reason": reason,
                "attempts": attempts,
                "candidate": candidate,
                "promoted": False,
            }

        if (
            type(expected_tests) is not int
            or expected_tests < 1
        ):
            raise ValueError("invalid_expected_tests")

        allowed_paths = frozenset(allowed_paths)
        expected_inventory = dict(expected_inventory)

        decision = classify_failure(reason, feedback)

        if not decision["model_candidate"]:
            return result(
                "deferred",
                decision["recommended_action"],
            )

        if not allowed_paths:
            return result("blocked", "patch_scope_denied")

        if inventory(workspace) != expected_inventory:
            return result(
                "blocked",
                "patch_workspace_changed",
            )

        while attempts < self.max_attempts:

            if not may_continue():
                return result("stopped", "operator_stop")

            if not budget_available():
                return result("deferred", "budget_unavailable")

            if inventory(workspace) != expected_inventory:
                return result(
                    "blocked",
                    "patch_workspace_changed",
                )

            attempts += 1

            # Trusted caller supplies the proposal adapter.
            # The adapter must reserve and account for
            # every actual provider request independently.
            proposal = propose(
                attempt=attempts,
                feedback=feedback,
                allowed_paths=allowed_paths,
            )

            if not may_continue():
                return result("stopped", "operator_stop")

            try:
                prepared = prepare_patch(
                    workspace,
                    proposal,
                    allowed_paths=allowed_paths,
                    expected_inventory=expected_inventory,
                )
            except ValueError:
                return result("blocked", "invalid_patch_proposal")

            fingerprint = (
                prepared["path"],
                prepared["before_sha256"],
                prepared["after_sha256"],
            )

            if fingerprint in seen:
                return result("blocked", "duplicate_patch")

            if not may_continue():
                return result("stopped", "operator_stop")

            if register_patch is not None:
                try:
                    registered = register_patch(*fingerprint)
                except ValueError as exc:
                    if str(exc) == "patch_total_limit":
                        return result("blocked", "patch_total_limit")
                    return result("blocked", "patch_history_denied")

                if registered is not True:
                    return result("blocked", "duplicate_patch")

            seen.add(fingerprint)

            verifier = IndependentPatchVerifier(
                expected_tests=expected_tests,
                may_continue=may_continue,
            )

            transaction = verify_patch_candidate(
                workspace,
                proposal,
                allowed_paths=allowed_paths,
                expected_inventory=expected_inventory,
                candidate_parent=candidate_parent,
                verifier=verifier,
                may_continue=may_continue,
                expected_tests=expected_tests,
            )

            if transaction["status"] == "verified":
                return result(
                    "verified",
                    transaction["reason"],
                    transaction["candidate"],
                )

            feedback = verifier.last_feedback

            decision = classify_failure(
                "verification_failed",
                feedback,
            )

            if not decision["model_candidate"]:
                return result(
                    "deferred",
                    decision["recommended_action"],
                )

        return result("blocked", "patch_attempt_limit")
