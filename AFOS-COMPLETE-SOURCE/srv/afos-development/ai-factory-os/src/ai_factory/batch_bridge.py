"""Offline integration of batch journal, Store and verifier.

The caller must hold the exclusive controller lock.
This bridge does not perform provider calls or finish tasks.
"""

import os
import stat

from pathlib import Path

from .batch_commit import BatchCommit
from .batch_confirm import confirm_batch
from .batch_journal import BatchJournal
from .patch_promotion import atomic_write, digest_inventory
from .patch_verifier import IndependentPatchVerifier
from .workspace import inventory


class BatchBridge:

    def __init__(self, store, manager):
        if os.geteuid() == 0:
            raise ValueError("root_execution_denied")

        self.store = store
        self.manager = manager
        self.commits = BatchCommit(store, manager)

        self.journal = BatchJournal(
            Path(store.root) / "batch-promotion-journal"
        )

    def recover(self, record, *, scope):
        current = self.journal.read(
            record["project_id"]
        )

        if current != record:
            raise ValueError("batch_journal_binding_invalid")

        result = self.commits.recover(
            record, scope=scope
        )

        state = self.commits.binding(
            record, scope=scope
        )["state"]

        if state not in (
            "committed", "rolled_back"
        ):
            raise RuntimeError("batch_recovery_incomplete")

        self.journal.clear(
            record["project_id"],
            expected_record=record,
        )

        return result

    def promote(
        self,
        record,
        candidate,
        *,
        scope,
        may_continue,
    ):
        if not may_continue():
            raise ValueError("operator_stop")

        if any(
            item["path"].startswith("tests/")
            for item in record["files"]
        ):
            raise ValueError("test_repair_gate_required")

        project_id = record["project_id"]

        workspace = self.manager.path(
            project_id
        ).resolve(strict=True)

        candidate = Path(candidate)

        if candidate.is_symlink():
            raise ValueError("batch_candidate_symlink")

        candidate = candidate.resolve(strict=True)

        if (
            candidate == workspace
            or candidate in workspace.parents
            or workspace in candidate.parents
        ):
            raise ValueError("batch_candidate_overlap")

        before, after = self.commits.validate_scope(
            record, scope
        )

        if inventory(workspace) != before:
            raise ValueError("batch_workspace_changed")

        if inventory(candidate) != after:
            raise ValueError("batch_candidate_changed")

        if self.journal.read(project_id) is not None:
            raise ValueError("pending_batch_journal")

        verifier = IndependentPatchVerifier(
            expected_tests=record["expected_tests"],
            may_continue=may_continue,
        )

        required = (
            "unittest_passed="
            + str(record["expected_tests"])
        )

        ok, evidence = verifier(candidate)

        if ok is not True or evidence != required:
            raise ValueError("batch_candidate_verification_failed")

        if (
            inventory(candidate) != after
            or inventory(workspace) != before
        ):
            raise ValueError("batch_inventory_changed")

        if not may_continue():
            raise ValueError("operator_stop")

        replacements = {}

        for item in record["files"]:
            path = item["path"]
            target = workspace / path

            mode = stat.S_IMODE(
                target.stat().st_mode
            )

            if mode != item["mode"]:
                raise ValueError("batch_file_mode_changed")

            replacements[path] = (
                candidate / path
            ).read_bytes()

        if (
            inventory(candidate) != after
            or inventory(workspace) != before
        ):
            raise ValueError("batch_inventory_changed")

        if self.manager.checkpoint(project_id) != record["before"]:
            raise ValueError("batch_checkpoint_changed")

        # SQLite must be prepared before any source write.
        self.commits.prepare(
            record, scope=scope
        )

        # A crash between these operations is handled
        # by the later startup recovery integration.
        self.journal.prepare(record)

        expected = dict(before)

        try:
            for item in record["files"]:
                if not may_continue():
                    raise ValueError("operator_stop")

                if inventory(workspace) != expected:
                    raise RuntimeError("batch_workspace_changed")

                if inventory(candidate) != after:
                    raise RuntimeError("batch_candidate_changed")

                path = item["path"]

                atomic_write(
                    workspace / path,
                    replacements[path],
                    item["mode"],
                )

                expected[path] = item["new_sha256"]

                if inventory(workspace) != expected:
                    raise RuntimeError("batch_write_mismatch")

            if inventory(workspace) != after:
                raise RuntimeError("batch_application_incomplete")

            if not may_continue():
                raise ValueError("operator_stop")

            if self.manager.checkpoint(project_id) != record["after"]:
                raise RuntimeError("batch_after_checkpoint_mismatch")

            result = confirm_batch(
                self.commits,
                record,
                scope=scope,
                verifier=verifier,
                may_continue=may_continue,
            )

        except BaseException:
            self.recover(
                record, scope=scope
            )

            raise

        if self.commits.binding(
            record, scope=scope
        )["state"] != "committed":
            raise RuntimeError("batch_commit_missing")

        self.journal.clear(
            project_id,
            expected_record=record,
        )

        return result
