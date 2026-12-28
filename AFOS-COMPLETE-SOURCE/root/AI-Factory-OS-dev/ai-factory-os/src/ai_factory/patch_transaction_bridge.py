"""Coordinate filesystem promotion with durable SQLite acceptance.

All operations require the exclusive controller lock.
SQLite acceptance is authoritative for managed promotions.
"""

import os
from pathlib import Path

from .patch_commit import PatchCommit
from .patch_promotion import promote_verified_patch
from .promotion_journal import PromotionJournal


class PatchTransactionBridge:

    def __init__(self, store, manager):
        if os.geteuid() == 0:
            raise ValueError(
                "patch_root_execution_denied"
            )

        self.store = store
        self.manager = manager
        self.commits = PatchCommit(store, manager)

        self.directory = (
            Path(store.root)
            / "managed-promotion-journal"
        )

        self.journal = PromotionJournal(
            manager,
            self.directory,
        )

    def prepare(
        self,
        *,
        task_id,
        project_id,
        session_id,
        expected_tests,
        **record,
    ):
        if self.journal.read(project_id):
            raise ValueError(
                "promotion_already_pending"
            )

        self.commits.prepare(
            task_id=task_id,
            project_id=project_id,
            session_id=session_id,
            before=record["before"],
            after=record["after"],
            expected_tests=expected_tests,
        )

        try:
            self.journal.prepare(
                project_id,
                **record,
            )
        except BaseException:
            # No source write has been authorized yet.
            if not self.journal.read(project_id):
                self.commits.mark_rolled_back(
                    session_id
                )
            raise

    def matching_record(
        self,
        project_id,
        journal_record,
    ):
        with self.store.tx() as conn:
            self.commits.initialize(conn)

            rows = list(conn.execute(
                "SELECT * FROM patch_commits "
                "WHERE project_id=? "
                "AND before_digest=? "
                "AND after_digest=? "
                "AND state IN "
                "('prepared','committed')",
                (
                    project_id,
                    journal_record["before"],
                    journal_record["after"],
                ),
            ))

            if len(rows) != 1:
                raise ValueError(
                    "managed_journal_binding_invalid"
                )

            return dict(rows[0])

    def recover_project(self, project_id):
        record = self.journal.read(project_id)

        if record is None:
            with self.store.tx() as conn:
                self.commits.initialize(conn)

                pending = [
                    dict(row)
                    for row in conn.execute(
                        "SELECT * FROM patch_commits "
                        "WHERE project_id=? "
                        "AND state='prepared'",
                        (project_id,),
                    )
                ]

            if len(pending) > 1:
                raise ValueError(
                    "multiple_pending_patch_commits"
                )

            if not pending:
                return "no_pending_promotion"

            session = pending[0]["session_id"]

            if self.commits.recovery_action(
                session
            ) != "preserve_original":
                raise ValueError(
                    "managed_journal_missing"
                )

            self.commits.mark_rolled_back(
                session
            )

            return "original_preserved"

        binding = self.matching_record(
            project_id,
            record,
        )

        session = binding["session_id"]

        action = self.commits.recovery_action(
            session
        )

        if action == "preserve_committed":
            # The database has accepted the exact
            # verified checkpoint. Never roll it back.
            self.journal.clear(project_id)
            return "committed_preserved"

        if record["state"] != "prepared":
            raise ValueError(
                "unconfirmed_journal_state"
            )

        if action not in (
            "preserve_original",
            "rollback_required",
        ):
            raise ValueError(
                "invalid_recovery_action"
            )

        result = self.journal.recover(
            project_id
        )

        self.commits.mark_rolled_back(
            session
        )

        return result

    def recover_all(self):
        projects = {
            row["id"]
            for row in self.store.read(
                "SELECT id FROM projects"
            )
        }

        # Unknown files or orphan project journals
        # require inspection rather than deletion.
        for path in self.directory.iterdir():
            if (
                path.is_symlink()
                or not path.is_file()
                or path.suffix != ".json"
                or not path.stem.isdigit()
                or path.stem != str(int(path.stem))
                or int(path.stem) not in projects
            ):
                raise ValueError(
                    "unknown_managed_journal"
                )

        results = {}

        for project_id in sorted(projects):
            result = self.recover_project(
                project_id
            )

            if result != "no_pending_promotion":
                results[project_id] = result

        return results

    def promote(
        self,
        *,
        task_id,
        project_id,
        session_id,
        candidate,
        expected_inventory,
        allowed_paths,
        expected_tests,
        verifier,
        may_continue,
    ):
        bridge = self

        class ManagedJournal:

            def prepare(self, project, **record):
                if project != project_id:
                    raise ValueError(
                        "patch_project_mismatch"
                    )

                bridge.prepare(
                    task_id=task_id,
                    project_id=project_id,
                    session_id=session_id,
                    expected_tests=expected_tests,
                    **record,
                )

            def commit(self, project):
                if project != project_id:
                    raise ValueError(
                        "patch_project_mismatch"
                    )

                # Called only after promotion has
                # independently verified the workspace
                # and persisted the new checkpoint.
                bridge.commits.confirm(
                    session_id,
                    evidence=(
                        "unittest_passed="
                        + str(expected_tests)
                    ),
                )

                # Do not mark the filesystem journal
                # committed before SQLite acceptance.
                # Startup recovery can safely clear it.

            def recover(self, project):
                return bridge.recover_project(
                    project
                )

        result = promote_verified_patch(
            self.manager,
            project_id,
            candidate,
            expected_inventory=expected_inventory,
            allowed_paths=allowed_paths,
            expected_tests=expected_tests,
            verifier=verifier,
            may_continue=may_continue,
            journal=ManagedJournal(),
        )

        recovered = self.recover_project(
            project_id
        )

        if recovered != "committed_preserved":
            raise RuntimeError(
                "patch_commit_not_confirmed"
            )

        return {
            **result,
            "sqlite_committed": True,
            "task_completed": False,
        }
