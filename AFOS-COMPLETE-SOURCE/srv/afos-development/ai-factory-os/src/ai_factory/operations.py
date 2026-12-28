"""Offline consistent backup of controller metadata, candidate workspaces and checkpoints."""
from pathlib import Path
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from .workspace import copy_tree, inventory, sync_dir


class OffsiteAdapter:
    """Explicit operator boundary for copying a verified snapshot elsewhere."""

    def publish(self, snapshot):
        raise NotImplementedError


class DisabledOffsiteAdapter(OffsiteAdapter):
    """Default adapter. It never writes or sends a backup."""

    def publish(self, snapshot):
        raise ValueError("offsite_disabled")


class FilesystemOffsiteAdapter(OffsiteAdapter):
    """Atomic local adapter that can stand in for a mounted offsite target.

    Network transports are intentionally outside this module. The adapter is
    disabled unless the caller explicitly opts in, and it only accepts a
    snapshot that passes the same manifest and SQLite checks as restore.
    """

    def __init__(self, destination, *, enabled=False):
        self._raw_destination = Path(destination)
        self.destination = self._raw_destination.resolve()
        self.enabled = enabled is True

    def publish(self, snapshot):
        if not self.enabled:
            raise ValueError("offsite_disabled")
        raw_snapshot = Path(snapshot)
        if raw_snapshot.is_symlink():
            raise ValueError("invalid_offsite_location")
        snapshot = raw_snapshot.resolve(strict=True)
        if self.destination == snapshot or snapshot in self.destination.parents:
            raise ValueError("invalid_offsite_location")
        if self._raw_destination.is_symlink():
            raise ValueError("invalid_offsite_location")
        verify(snapshot)
        self.destination.mkdir(parents=True, exist_ok=True, mode=0o700)
        target = self.destination / snapshot.name
        if target.exists():
            raise ValueError("offsite_destination_exists")
        staged = Path(tempfile.mkdtemp(prefix=".af-offsite-",
                                       dir=self.destination))
        try:
            for base, dirs, files in os.walk(snapshot, followlinks=False):
                relative = Path(base).relative_to(snapshot)
                out = staged / relative
                out.mkdir(parents=True, exist_ok=True, mode=0o700)
                for name in files:
                    source = Path(base) / name
                    if source.is_symlink() or not source.is_file():
                        raise ValueError("unsafe_offsite_file")
                    destination = out / name
                    with source.open("rb") as src, destination.open("xb") as dst:
                        shutil.copyfileobj(src, dst)
                        dst.flush()
                        os.fsync(dst.fileno())
            verify(staged)
            os.replace(staged, target)
            sync_dir(self.destination)
            return target
        finally:
            if staged.exists():
                shutil.rmtree(staged)


def prune_backups(directory, retain=3):
    """Remove only verified backup directories older than the retention set."""
    if type(retain) is not int or retain < 1:
        raise ValueError("invalid_backup_retention")
    raw_root = Path(directory)
    if raw_root.is_symlink():
        raise ValueError("invalid_backup_directory")
    root = raw_root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("invalid_backup_directory")
    candidates = [
        item for item in root.iterdir()
        if item.is_dir() and not item.is_symlink()
        and not item.name.startswith(".")
    ]
    candidates.sort(key=lambda item: item.stat().st_mtime_ns, reverse=True)
    # Validate every visible snapshot before deleting any of them. This keeps
    # retention fail-closed and avoids partial deletion when a retained or old
    # snapshot is corrupt or incomplete.
    for item in candidates:
        verify(item)
    removed = []
    for item in candidates[retain:]:
        shutil.rmtree(item)
        removed.append(item)
    if removed:
        sync_dir(root)
    return removed

def sha(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk=f.read(65536)
            if not chunk: return h.hexdigest()
            h.update(chunk)

def backup(store,workspace,destination):
    """Call with the controller lock, or internally between task claims."""
    destination=Path(destination).resolve()
    if destination.exists():raise ValueError("destination_exists")
    if destination==store.root or destination in store.root.parents:
        raise ValueError("invalid_backup_location")
    if destination.is_relative_to(workspace.projects) or destination.is_relative_to(workspace.snapshots):
        raise ValueError("invalid_backup_location")
    destination.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    staged=Path(tempfile.mkdtemp(prefix=".af-backup-",dir=destination.parent))
    try:
        source=store.connect()
        target=sqlite3.connect(staged/"state.sqlite3")
        try:
            source.backup(target)
            if target.execute("PRAGMA integrity_check").fetchone()[0]!="ok":
                raise ValueError("backup_database_integrity")
            if target.execute("PRAGMA foreign_key_check").fetchone():
                raise ValueError("backup_database_foreign_keys")
        finally:
            target.close();source.close()
        with (staged/"state.sqlite3").open("rb") as f:os.fsync(f.fileno())
        for group in ("projects","checkpoints"):
            dest=staged/group;dest.mkdir()
            origin=store.root/group
            for item in sorted(origin.iterdir()):
                if item.name.startswith("."):continue
                valid=(item.name.isascii() and item.name.isdecimal()) if group=="projects" else                      (len(item.name)==64 and all(x in "0123456789abcdef" for x in item.name))
                if not valid or item.is_symlink() or not item.is_dir():
                    raise ValueError("unsafe_backup_entry")
                output=dest/item.name;output.mkdir()
                copy_tree(item,output)
            sync_dir(dest)
        manifest={"format":1,"files":{}}
        for base,dirs,files in os.walk(staged):
            for name in files:
                p=Path(base)/name
                manifest["files"][str(p.relative_to(staged))]=sha(p)
        with (staged/"manifest.json").open("x",encoding="utf-8") as f:
            json.dump(manifest,f,sort_keys=True);f.flush();os.fsync(f.fileno())
        sync_dir(staged)
        verify(staged)
        os.rename(staged,destination);sync_dir(destination.parent)
        return destination
    finally:
        if staged.exists():shutil.rmtree(staged)

def verify(directory):
    raw_directory = Path(directory)
    if raw_directory.is_symlink():
        raise ValueError("invalid_backup_directory")
    directory=raw_directory.resolve(strict=True)
    if not directory.is_dir():
        raise ValueError("invalid_backup_directory")
    meta=directory/"manifest.json"
    if meta.is_symlink() or not meta.is_file() or meta.stat().st_size>16*1024*1024:
        raise ValueError("invalid_backup_manifest")
    try:
        manifest=json.loads(meta.read_text())
    except (OSError, ValueError) as exc:
        raise ValueError("invalid_backup_manifest") from exc
    if manifest.get("format")!=1 or not isinstance(manifest.get("files"),dict):
        raise ValueError("invalid_backup_manifest")
    actual={}
    for base,dirs,files in os.walk(directory,followlinks=False):
        for d in dirs:
            if (Path(base)/d).is_symlink():raise ValueError("backup_symlink")
        for n in files:
            p=Path(base)/n
            if p==meta:continue
            if p.is_symlink() or not p.is_file():raise ValueError("unsafe_backup_file")
            actual[str(p.relative_to(directory))]=sha(p)
    if actual!=manifest["files"]:raise ValueError("backup_hash_mismatch")
    database = directory / "state.sqlite3"
    if database.is_symlink() or not database.is_file():
        raise ValueError("backup_db_invalid")
    try:
        c=sqlite3.connect(database.as_uri()+"?mode=ro&immutable=1",uri=True)
    except (OSError, sqlite3.Error) as exc:
        raise ValueError("backup_db_invalid") from exc
    try:
        try:
            invalid = (c.execute("PRAGMA integrity_check").fetchone()[0]!="ok"
                       or c.execute("PRAGMA foreign_key_check").fetchone())
        except sqlite3.Error as exc:
            raise ValueError("backup_db_invalid") from exc
        if invalid:
            raise ValueError("backup_db_invalid")
    finally:c.close()
    return True

def restore_copy(directory,destination):
    directory=Path(directory).resolve(strict=True)
    destination=Path(destination).resolve()
    if destination.exists() or directory in destination.parents:
        raise ValueError("invalid_restore_destination")
    verify(directory)
    destination.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    staged=Path(tempfile.mkdtemp(prefix=".af-restore-",dir=destination.parent))
    try:
        for group in ("projects","checkpoints"):
            (staged/group).mkdir()
            for item in (directory/group).iterdir():
                output=staged/group/item.name
                output.mkdir()
                copy_tree(item,output)
            sync_dir(staged/group)
        with (staged/"state.sqlite3").open("xb") as f:
            with (directory/"state.sqlite3").open("rb") as src:shutil.copyfileobj(src,f)
            f.flush();os.fsync(f.fileno())
        shutil.copyfile(directory/"manifest.json",staged/"manifest.json")
        verify(staged)
        (staged/"manifest.json").unlink()
        sync_dir(staged)
        os.rename(staged,destination);sync_dir(destination.parent)
        return destination
    finally:
        if staged.exists():shutil.rmtree(staged)
