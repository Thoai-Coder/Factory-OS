"""Bounded coordination of task-scoped direct patch proposals.

No task completion or workspace promotion is performed here.
The caller must hold the exclusive controller lock.
"""

import os
from pathlib import Path

from .workspace import inventory
from .patch_promotion import digest_inventory
from .patch_control import PatchControl
from .patch_provider import PatchProvider
from .provider import ProviderError
from .feedback_store import load_feedback
from .failure_classifier import classify_failure
from .direct_patch import validate_source_path


class PatchCoordinator:

    def __init__(self, store, provider, workspace_manager):
        self.store = store
        self.provider = provider
        self.manager = workspace_manager

    @staticmethod
    def result(status, reason, **extra):
        return {
            "status": status,
            "reason": reason,
            "promoted": False,
            **extra,
        }

    def run(
        self,
        *,
        task_id,
        project_id,
        session_id,
        checkpoint,
        allowed_paths,
        expected_tests,
        objective,
        source_export_authorized=False,
    ):
        if os.geteuid() == 0:
            return self.result(
                "blocked", "patch_root_execution_denied"
            )

        if source_export_authorized is not True:
            return self.result(
                "deferred", "source_export_denied"
            )

        if type(expected_tests) is not int or expected_tests < 1:
            return self.result(
                "blocked", "invalid_expected_tests"
            )

        task = self.store.task(task_id)

        if (
            not task
            or task["project_id"] != project_id
            or task["last_hash"] != checkpoint
            or not self.store.may_continue(task_id)
        ):
            return self.result(
                "deferred", "patch_task_not_eligible"
            )

        sessions = self.store.read(
            "SELECT id FROM sessions "
            "WHERE id=? AND task_id=? AND ended IS NULL",
            (session_id, task_id),
        )

        if not sessions:
            return self.result(
                "deferred", "patch_session_closed"
            )

        feedback = load_feedback(
            self.store, task_id, checkpoint
        )

        decision = classify_failure(
            "verification_failed", feedback
        )

        if not decision["model_candidate"]:
            return self.result(
                "deferred",
                decision["recommended_action"],
            )

        if feedback["expected_tests"] != expected_tests:
            return self.result(
                "blocked", "patch_test_count_changed"
            )

        workspace = self.manager.path(project_id)
        baseline = inventory(workspace)

        if digest_inventory(baseline) != checkpoint:
            return self.result(
                "blocked", "patch_checkpoint_changed"
            )

        try:
            paths = frozenset(allowed_paths)

            if not paths:
                raise ValueError("empty_scope")

            for name in paths:
                validate_source_path(name)

                if name not in baseline:
                    raise ValueError("unknown_source")

        except (TypeError, ValueError):
            return self.result(
                "blocked", "patch_scope_denied"
            )

        parent = (
            Path(self.store.root)
            / "direct-patch-candidates"
        )

        if parent.is_symlink():
            return self.result(
                "blocked", "unsafe_candidate_parent"
            )

        parent.mkdir(mode=0o700, exist_ok=True)

        info = parent.stat()

        if (
            not parent.is_dir()
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o077
        ):
            return self.result(
                "blocked", "unsafe_candidate_parent"
            )

        try:
            adapter = PatchProvider(
                self.provider,
                task_id=task_id,
                session_id=session_id,
                checkpoint=checkpoint,
                workspace=workspace,
                expected_inventory=baseline,
                allowed_paths=paths,
                objective=objective,
                source_export_authorized=True,
            )

            control = PatchControl(
                self.store,
                task_id=task_id,
                checkpoint=checkpoint,
                budget_available=adapter.can_propose,
                max_total=4,
            )

            result = control.run(
                workspace,
                reason="verification_failed",
                feedback=feedback,
                allowed_paths=paths,
                expected_inventory=baseline,
                expected_tests=expected_tests,
                candidate_parent=parent,
                propose=adapter.propose,
                max_attempts=1,
            )

        except (ProviderError, ValueError) as exc:
            from .patch_security import (
                safe_category, apply_provider_failure
            )

            category = safe_category(exc)
            cfg = getattr(self.provider, "cfg", None)

            disposition = "blocked"

            if cfg is not None:
                disposition = apply_provider_failure(
                    self.store, cfg, category
                )

            if inventory(workspace) != baseline:
                raise RuntimeError(
                    "patch_original_mutated"
                )

            return self.result(
                "deferred",
                "patch_provider_error",
                provider_category=category,
                disposition=disposition,
                fallback_allowed=False,
            )

        if inventory(workspace) != baseline:
            raise RuntimeError("patch_original_mutated")

        return result
