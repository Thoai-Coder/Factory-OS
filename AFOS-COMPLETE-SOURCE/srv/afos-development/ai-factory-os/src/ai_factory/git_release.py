"""Local Git worktrees and an approval-gated release journal.

This module only prepares and records candidate releases. Activation changes a
local registry in the state directory. It never starts a service, pushes Git,
or deploys to a host.
"""

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time


NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
EVIDENCE = re.compile(r"^unittest_passed=[1-9][0-9]*$")


def _safe_name(value, label):
    if not isinstance(value, str) or NAME.fullmatch(value) is None:
        raise ValueError("invalid_" + label)
    return value


def _safe_ref(value):
    if not isinstance(value, str) or not value or len(value) > 256:
        raise ValueError("invalid_git_ref")
    if value.startswith("-") or any(ord(char) < 32 for char in value):
        raise ValueError("invalid_git_ref")
    return value


def _atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".partial-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            os.fchmod(stream.fileno(), 0o600)
            json.dump(data, stream, ensure_ascii=False, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class GitReleaseManager:
    """Manage local worktrees and durable approval state."""

    def __init__(self, repository, state_root, *, runner=subprocess.run,
                 clock=time.time):
        self.repository = Path(repository).resolve(strict=True)
        if not self.repository.is_dir() or self.repository.is_symlink():
            raise ValueError("invalid_git_repository")
        git_marker = self.repository / ".git"
        if not git_marker.exists() or git_marker.is_symlink():
            raise ValueError("git_repository_required")
        self.state_root = Path(state_root).resolve()
        self.state_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        metadata = self.state_root.stat()
        if metadata.st_uid != os.geteuid() or metadata.st_mode & 0o077:
            raise ValueError("unsafe_release_state")
        self.worktrees = self.state_root / "worktrees"
        self.releases = self.state_root / "releases"
        self.worktrees.mkdir(mode=0o700, exist_ok=True)
        self.releases.mkdir(mode=0o700, exist_ok=True)
        self.runner = runner
        self.clock = clock

    def _command(self, *args, cwd=None):
        result = self.runner(
            ["git", *args],
            cwd=str(cwd or self.repository),
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode != 0:
            raise ValueError("git_command_failed")
        return result.stdout.strip()

    def _worktree_record_path(self, worktree_id):
        return self.worktrees / (_safe_name(worktree_id, "worktree_id") + ".json")

    def _release_path(self, release_id):
        return self.releases / (_safe_name(release_id, "release_id") + ".json")

    @staticmethod
    def _read(path):
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            raise ValueError("release_metadata_invalid")
        if not isinstance(data, dict):
            raise ValueError("release_metadata_invalid")
        return data

    def create_worktree(self, worktree_id, ref):
        worktree_id = _safe_name(worktree_id, "worktree_id")
        ref = _safe_ref(ref)
        record_path = self._worktree_record_path(worktree_id)
        target = (self.worktrees / worktree_id).resolve()
        if record_path.exists() or target.exists() or target.is_symlink():
            raise ValueError("worktree_exists")
        self._command("worktree", "add", "--detach", str(target), ref)
        try:
            if not target.is_dir() or (target / ".git").is_symlink():
                raise ValueError("worktree_missing")
            commit = self._command("-C", str(target), "rev-parse", "HEAD")
            if not re.fullmatch(r"[0-9a-f]{40,64}", commit):
                raise ValueError("git_commit_invalid")
            record = {
                "worktree_id": worktree_id,
                "path": str(target),
                "ref": ref,
                "commit": commit,
                "created": self.clock(),
                "state": "created",
            }
            _atomic_json(record_path, record)
            return record
        except BaseException:
            try:
                self._command("worktree", "remove", str(target))
            except (ValueError, OSError):
                pass
            raise

    def remove_worktree(self, worktree_id):
        record_path = self._worktree_record_path(worktree_id)
        record = self._read(record_path)
        if record.get("state") != "created":
            raise ValueError("worktree_in_use")
        target = Path(record.get("path", "")).resolve()
        if target.parent != self.worktrees.resolve() or target.name != worktree_id:
            raise ValueError("worktree_scope_violation")
        self._command("worktree", "remove", str(target))
        record["state"] = "removed"
        record["removed"] = self.clock()
        _atomic_json(record_path, record)

    def prepare(self, release_id, worktree_id, *, evidence):
        release_id = _safe_name(release_id, "release_id")
        if not isinstance(evidence, str) or EVIDENCE.fullmatch(evidence) is None:
            raise ValueError("release_evidence_required")
        path = self._release_path(release_id)
        if path.exists():
            raise ValueError("release_exists")
        worktree = self._read(self._worktree_record_path(worktree_id))
        if worktree.get("state") != "created":
            raise ValueError("worktree_not_available")
        record = {
            "release_id": release_id,
            "worktree_id": worktree["worktree_id"],
            "commit": worktree["commit"],
            "evidence": evidence,
            "state": "prepared",
            "created": self.clock(),
        }
        _atomic_json(path, record)
        return record

    def approve(self, release_id, *, operator):
        path = self._release_path(release_id)
        record = self._read(path)
        if record.get("state") != "prepared":
            raise ValueError("release_not_pending_approval")
        if not isinstance(operator, str) or not operator.strip() or len(operator) > 120:
            raise ValueError("operator_approval_required")
        record.update({"state": "approved", "approved_by": operator.strip(),
                       "approved": self.clock()})
        _atomic_json(path, record)
        return record

    def activate(self, release_id, *, verify):
        path = self._release_path(release_id)
        record = self._read(path)
        if record.get("state") != "approved":
            raise ValueError("release_approval_required")
        if verify() is not True:
            raise ValueError("release_verification_failed")
        active_path = self.state_root / "active.json"
        previous = None
        if active_path.exists():
            active = self._read(active_path)
            previous = active.get("release_id")
        record.update({"state": "active", "activated": self.clock(),
                       "previous_release": previous})
        _atomic_json(path, record)
        _atomic_json(active_path, {
            "release_id": release_id,
            "commit": record["commit"],
            "activated": record["activated"],
        })
        return record

    def rollback(self, release_id, *, operator):
        path = self._release_path(release_id)
        record = self._read(path)
        if record.get("state") != "active":
            raise ValueError("release_not_active")
        if not isinstance(operator, str) or not operator.strip():
            raise ValueError("operator_approval_required")
        previous = record.get("previous_release")
        active_path = self.state_root / "active.json"
        if previous is None:
            if active_path.exists():
                active_path.unlink()
        else:
            prior = self._read(self._release_path(previous))
            if prior.get("state") not in ("active", "rolled_back"):
                raise ValueError("rollback_target_invalid")
            _atomic_json(active_path, {
                "release_id": previous,
                "commit": prior["commit"],
                "activated": self.clock(),
            })
        record.update({"state": "rolled_back", "rolled_back": self.clock(),
                       "rolled_back_by": operator.strip()})
        _atomic_json(path, record)
        return record

    def active(self):
        path = self.state_root / "active.json"
        return self._read(path) if path.exists() else None
