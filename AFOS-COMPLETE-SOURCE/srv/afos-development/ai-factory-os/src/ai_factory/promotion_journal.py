"""Durable single-file promotion journal.

All operations require the exclusive controller lock.
Recovery never calls a provider or modifies the API ledger.
"""

import hashlib
import json
import os
import re
import stat
from pathlib import Path

from .direct_patch import validate_source_path
from .workspace import inventory, sync_dir
from .patch_promotion import atomic_write, digest_inventory


HEX = re.compile(r"[a-f0-9]{64}")
MAX_JOURNAL = 16384


def valid_digest(value):
    return isinstance(value, str) and HEX.fullmatch(value) is not None


class PromotionJournal:

    def __init__(self, manager, directory):
        if os.geteuid() == 0:
            raise ValueError("journal_root_execution_denied")

        self.manager = manager
        self.directory = Path(directory)

        if self.directory.is_symlink():
            raise ValueError("unsafe_journal_directory")

        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)

        info = self.directory.stat()

        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) & 0o077
        ):
            raise ValueError("unsafe_journal_directory")

        self.directory = self.directory.resolve()
        sync_dir(self.directory.parent)

    def path(self, project_id):
        if type(project_id) is not int or project_id <= 0:
            raise ValueError("invalid_journal_project")

        return self.directory / (
            str(project_id) + ".json"
        )

    def validate(self, record, project_id):
        if not isinstance(record, dict):
            raise ValueError("invalid_promotion_journal")

        if set(record) != {
            "version", "project_id", "state",
            "path", "before", "after",
            "old_sha256", "new_sha256", "mode",
        }:
            raise ValueError("invalid_promotion_journal")

        if (
            type(record["version"]) is not int
            or record["version"] != 1
            or type(record["project_id"]) is not int
            or record["project_id"] != project_id
            or record["state"] not in (
                "prepared", "committed"
            )
        ):
            raise ValueError("invalid_promotion_journal")

        validate_source_path(record["path"])

        for key in (
            "before", "after",
            "old_sha256", "new_sha256",
        ):
            if not valid_digest(record[key]):
                raise ValueError("invalid_journal_digest")

        if (
            record["before"] == record["after"]
            or record["old_sha256"] == record["new_sha256"]
        ):
            raise ValueError("invalid_journal_transition")

        mode = record["mode"]

        if type(mode) is not int or not 0 <= mode <= 0o777:
            raise ValueError("invalid_journal_mode")

        return record

    def read(self, project_id):
        path = self.path(project_id)

        if path.is_symlink():
            raise ValueError("unsafe_journal_file")

        if not path.exists():
            return None

        info = path.stat()

        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) & 0o077
            or info.st_size > MAX_JOURNAL
        ):
            raise ValueError("unsafe_journal_file")

        def unique(pairs):
            result = {}

            for key, value in pairs:
                if key in result:
                    raise ValueError("duplicate_journal_key")

                result[key] = value

            return result

        try:
            record = json.loads(
                path.read_bytes(),
                object_pairs_hook=unique,
            )
        except (ValueError, UnicodeError, RecursionError):
            raise ValueError("invalid_promotion_journal") from None

        return self.validate(record, project_id)

    def write(self, project_id, record):
        self.validate(record, project_id)

        raw = json.dumps(
            record,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")

        if len(raw) > MAX_JOURNAL:
            raise ValueError("journal_size_limit")

        atomic_write(self.path(project_id), raw, 0o600)

    def baseline(self, record):
        snapshot = (
            self.manager.snapshots / record["before"]
        )

        if snapshot.is_symlink() or not snapshot.is_dir():
            raise ValueError("journal_backup_missing")

        original = inventory(snapshot)

        if digest_inventory(original) != record["before"]:
            raise ValueError("journal_backup_integrity")

        name = record["path"]

        if original.get(name) != record["old_sha256"]:
            raise ValueError("journal_backup_integrity")

        proposed = dict(original)
        proposed[name] = record["new_sha256"]

        if digest_inventory(proposed) != record["after"]:
            raise ValueError("journal_transition_integrity")

        return snapshot, original, proposed

    def prepare(
        self,
        project_id,
        *,
        path,
        before,
        after,
        old_sha256,
        new_sha256,
        mode,
    ):
        if self.read(project_id) is not None:
            raise ValueError("promotion_already_pending")

        record = {
            "version": 1,
            "project_id": project_id,
            "state": "prepared",
            "path": path,
            "before": before,
            "after": after,
            "old_sha256": old_sha256,
            "new_sha256": new_sha256,
            "mode": mode,
        }

        self.validate(record, project_id)

        _, original, _ = self.baseline(record)

        workspace = self.manager.path(project_id)

        if inventory(workspace) != original:
            raise ValueError("journal_workspace_changed")

        self.write(project_id, record)

    def commit(self, project_id):
        record = self.read(project_id)

        if not record or record["state"] != "prepared":
            raise ValueError("promotion_not_prepared")

        _, _, proposed = self.baseline(record)

        if inventory(
            self.manager.path(project_id)
        ) != proposed:
            raise ValueError("journal_workspace_changed")

        record["state"] = "committed"

        self.write(project_id, record)

    def clear(self, project_id):
        path = self.path(project_id)
        path.unlink()
        sync_dir(self.directory)

    def recover(self, project_id):
        record = self.read(project_id)

        if record is None:
            return "no_pending_promotion"

        snapshot, original, proposed = self.baseline(record)

        workspace = self.manager.path(project_id)
        current = inventory(workspace)

        if record["state"] == "committed":
            if current != proposed:
                raise ValueError("journal_workspace_changed")

            self.clear(project_id)
            return "committed_preserved"

        if current == original:
            self.clear(project_id)
            return "original_preserved"

        if current != proposed:
            raise ValueError("journal_workspace_changed")

        name = record["path"]
        old = (snapshot / name).read_bytes()

        if (
            hashlib.sha256(old).hexdigest()
            != record["old_sha256"]
        ):
            raise ValueError("journal_backup_integrity")

        atomic_write(
            workspace / name,
            old,
            record["mode"],
        )

        if inventory(workspace) != original:
            raise RuntimeError("journal_rollback_failed")

        if self.manager.checkpoint(project_id) != record["before"]:
            raise RuntimeError("journal_rollback_failed")

        self.clear(project_id)

        return "rolled_back"
