"""Durable prepared records for bounded multi-file transactions."""

import json
import os
import re
import stat

from pathlib import Path

from .patch_scope import (
    valid_digest,
    validate_test_path,
    MAX_REPAIR_FILES,
)
from .direct_patch import validate_source_path
from .patch_promotion import atomic_write
from .workspace import sync_dir


MAX_RECORD_BYTES = 16384


def unique_object(pairs):
    result = {}

    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_journal_key")

        result[key] = value

    return result


def positive_id(value):
    return type(value) is int and value > 0


def validate_record(record):
    if type(record) is not dict:
        raise ValueError("invalid_journal_record")

    required = {
        "version",
        "task_id",
        "project_id",
        "session_id",
        "before",
        "after",
        "expected_tests",
        "files",
    }

    if set(record) != required:
        raise ValueError("invalid_journal_fields")

    if type(record["version"]) is not int or record["version"] != 1:
        raise ValueError("invalid_journal_version")

    for name in (
        "task_id",
        "project_id",
        "expected_tests",
    ):
        if not positive_id(record[name]):
            raise ValueError("invalid_journal_identifier")

    session = record["session_id"]

    if (
        type(session) is not str
        or not re.fullmatch(
            r"[A-Za-z0-9_-]{1,128}", session
        )
    ):
        raise ValueError("invalid_session_id")

    before = record["before"]
    after = record["after"]

    if not valid_digest(before) or not valid_digest(after):
        raise ValueError("invalid_checkpoint")

    if before == after:
        raise ValueError("unchanged_checkpoint")

    files = record["files"]

    if (
        type(files) is not list
        or not 1 <= len(files) <= MAX_REPAIR_FILES
    ):
        raise ValueError("journal_file_limit")

    seen = set()

    for item in files:
        if type(item) is not dict:
            raise ValueError("invalid_file_record")

        if set(item) != {
            "path", "old_sha256", "new_sha256", "mode"
        }:
            raise ValueError("invalid_file_fields")

        path = item["path"]

        if type(path) is not str:
            raise ValueError("invalid_file_path")

        if path.startswith("tests/"):
            validate_test_path(path)
        else:
            validate_source_path(path)

        if path in seen:
            raise ValueError("duplicate_file_path")

        seen.add(path)

        old = item["old_sha256"]
        new = item["new_sha256"]

        if not valid_digest(old) or not valid_digest(new):
            raise ValueError("invalid_file_digest")

        if old == new:
            raise ValueError("unchanged_file")

        mode = item["mode"]

        if type(mode) is not int or not 0 <= mode <= 0o777:
            raise ValueError("invalid_file_mode")

    return record


class BatchJournal:

    def __init__(self, directory):
        if os.getuid() == 0:
            raise ValueError("root_execution_denied")

        directory = Path(directory)

        if directory.is_symlink():
            raise ValueError("journal_directory_symlink")

        directory.mkdir(mode=0o700, exist_ok=True)

        self.directory = directory.resolve(strict=True)

        self.check_directory()

        sync_dir(self.directory.parent)

    def check_directory(self):
        info = self.directory.lstat()

        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            raise ValueError("invalid_journal_directory")

    def path(self, project_id):
        if not positive_id(project_id):
            raise ValueError("invalid_project_id")

        return self.directory / (
            str(project_id) + ".json"
        )

    def read(self, project_id):
        self.check_directory()

        path = self.path(project_id)

        try:
            fd = os.open(
                path,
                os.O_RDONLY
                | os.O_NOFOLLOW
                | os.O_NONBLOCK,
            )
        except FileNotFoundError:
            return None

        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())

            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_nlink != 1
                or info.st_mode & 0o077
                or info.st_size > MAX_RECORD_BYTES
            ):
                raise ValueError("invalid_journal_file")

            raw = handle.read(MAX_RECORD_BYTES + 1)

        if len(raw) > MAX_RECORD_BYTES:
            raise ValueError("journal_size_limit")

        record = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=unique_object,
        )

        validate_record(record)

        if record["project_id"] != project_id:
            raise ValueError("journal_project_mismatch")

        return record

    def prepare(self, record):
        self.check_directory()
        validate_record(record)

        project_id = record["project_id"]
        path = self.path(project_id)

        if path.exists() or path.is_symlink():
            raise ValueError("pending_batch_journal")

        raw = json.dumps(
            record,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")

        if len(raw) > MAX_RECORD_BYTES:
            raise ValueError("journal_size_limit")

        atomic_write(path, raw, 0o600)

        if self.read(project_id) != record:
            raise RuntimeError("journal_write_mismatch")

        return record

    def clear(self, project_id, *, expected_record):
        current = self.read(project_id)

        if current is None:
            return False

        if current != expected_record:
            raise ValueError("journal_record_mismatch")

        self.path(project_id).unlink()

        sync_dir(self.directory)

        return True
