"""Persistent patch admission using existing task state.

The budget callback must use the existing provider policy.
This module does not reserve, refund or grant API requests.
"""

from .patch_history import PatchHistory, patch_fingerprint
from .direct_patch_worker import DirectPatchWorker


class PatchControl:

    def __init__(
        self,
        store,
        *,
        task_id,
        checkpoint,
        budget_available,
        max_total=4,
    ):
        if type(max_total) is not int or not 1 <= max_total <= 20:
            raise ValueError("invalid_patch_total_limit")

        PatchHistory._validate_task(task_id)
        PatchHistory._validate_digest(checkpoint)

        self.store = store
        self.task_id = task_id
        self.checkpoint = checkpoint
        self.history = PatchHistory(store)
        self.budget_available = budget_available
        self.max_total = max_total

    def may_continue(self):
        task = self.store.task(self.task_id)

        return bool(
            task
            and task["status"] == "running"
            and task["last_hash"] == self.checkpoint
            and self.store.may_continue(self.task_id)
        )

    def can_propose(self):
        return bool(
            self.may_continue()
            and self.history.count(self.task_id) < self.max_total
            and self.budget_available()
        )

    def register(self, path, before, after):
        if not self.may_continue():
            raise ValueError("patch_task_not_running")

        fingerprint = patch_fingerprint(path, before, after)

        return self.history.register(
            self.task_id,
            self.checkpoint,
            fingerprint,
            max_total=self.max_total,
        )

    def run(self, workspace, *, max_attempts=2, **options):
        forbidden = {
            "may_continue",
            "budget_available",
            "register_patch",
        }

        if forbidden.intersection(options):
            raise ValueError("patch_control_override_denied")

        return DirectPatchWorker(
            max_attempts=max_attempts
        ).run(
            workspace,
            may_continue=self.may_continue,
            budget_available=self.can_propose,
            register_patch=self.register,
            **options,
        )
