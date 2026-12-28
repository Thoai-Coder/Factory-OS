from pathlib import Path
from contextlib import contextmanager
import hashlib
import os
import shutil
import stat
import tempfile

MAX_FILES=1500
MAX_FILE=2*1024*1024
MAX_TOTAL=32*1024*1024
MAX_SNAPSHOTS=64
EXCLUDED={".git",".venv","venv","__pycache__","node_modules",".env",".codex",".ssh",".aws",".staging",
          "credentials","secrets",".config","state","id_rsa","id_ed25519"}
SECRET_SUFFIX={".key",".pem",".p12",".pfx",".sqlite",".sqlite3",".db",".token"}

APPROVED_SOURCE_PATHS = frozenset({
    "src/ai_factory/credential_guard.py",
    "tests/test_credential_guard.py",
    "tests/test_credential_reload.py",
    "tests/test_credential_transport_guard.py",
})

def allowed(name):
    low=name.lower()
    return (low not in {item.lower() for item in EXCLUDED} and not low.startswith(".env") and not low.startswith(".git")
            and not low.endswith(tuple(SECRET_SUFFIX)) and "credential" not in low and "secret" not in low
            and not low.endswith("token.json") and not low.startswith("client_secret"))

def sync_dir(p):
    fd=os.open(p,os.O_RDONLY|os.O_DIRECTORY)
    try: os.fsync(fd)
    finally: os.close(fd)

def files(root, *, importing=False):
    root=Path(root)
    result=[]
    total=0
    if not root.is_dir() or root.is_symlink():
        raise ValueError("invalid_workspace")
    for base,dirs,names in os.walk(root,followlinks=False):
        dirs.sort(); names.sort()
        for n in list(dirs):
            p=Path(base)/n
            if not allowed(n):
                if importing or n=="__pycache__":
                    dirs.remove(n); continue
                raise ValueError("disallowed_workspace_entry")
            if p.is_symlink():
                raise ValueError("workspace_symlink")
        for n in names:
            p=Path(base)/n
            relative = p.relative_to(root).as_posix()
            approved_source = relative in APPROVED_SOURCE_PATHS
            if (not allowed(n) and not approved_source) or n.endswith(".pyc"):
                if importing or n.endswith(".pyc"):
                    continue
                raise ValueError("disallowed_workspace_entry")
            st=p.lstat()
            if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1:
                raise ValueError("unsafe_workspace_file")
            total+=st.st_size
            if st.st_size>MAX_FILE or total>MAX_TOTAL or len(result)>=MAX_FILES:
                raise ValueError("workspace_limit")
            result.append((str(p.relative_to(root)),p))
    return sorted(result)

def inventory(root,*,importing=False):
    return {n:hashlib.sha256(p.read_bytes()).hexdigest() for n,p in files(root,importing=importing)}

def inventory_digest(content):
    return hashlib.sha256(
        "".join(n+"\0"+h+"\n" for n,h in sorted(content.items())).encode()
    ).hexdigest()

def copy_tree(src,dst,*,importing=False):
    for n,p in files(src,importing=importing):
        target=dst/n
        target.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        with target.open("xb") as f:
            f.write(p.read_bytes()); f.flush(); os.fsync(f.fileno())
    for base,_,_ in os.walk(dst,topdown=False):
        sync_dir(base)

class Workspace:
    def __init__(self,root):
        self.root=Path(root).resolve()
        self.projects=self.root/"projects"
        self.snapshots=self.root/"checkpoints"
        self.projects.mkdir(mode=0o700,exist_ok=True)
        self.snapshots.mkdir(mode=0o700,exist_ok=True)

    def path(self,project):
        p=self.projects/str(int(project))
        p.mkdir(mode=0o700,exist_ok=True)
        return p

    def import_source(self,project,source):
        source=Path(source).resolve(strict=True)
        dst=self.path(project)
        if source==dst or source in dst.parents or dst in source.parents or any(dst.iterdir()):
            raise ValueError("unsafe_import")
        # Owner-selected local source only. Import should be performed with controller stopped.
        staged=Path(tempfile.mkdtemp(dir=self.projects,prefix=".import-"))
        try:
            copy_tree(source,staged,importing=True)
            dst.rmdir()
            os.replace(staged,dst)
            sync_dir(self.projects)
        finally:
            if staged.exists(): shutil.rmtree(staged)

    def checkpoint(self,project):
        p=self.path(project)
        content=inventory(p)
        digest=inventory_digest(content)
        target=self.snapshots/digest
        if not target.exists():
            if len([x for x in self.snapshots.iterdir() if x.is_dir() and not x.name.startswith(".")])>=MAX_SNAPSHOTS:
                raise ValueError("snapshot_limit")
            staged=Path(tempfile.mkdtemp(dir=self.snapshots,prefix=".partial-"))
            try:
                copy_tree(p,staged)
                if inventory(staged)!=content:
                    raise ValueError("workspace_changed")
                os.replace(staged,target)
                sync_dir(self.snapshots)
            finally:
                if staged.exists(): shutil.rmtree(staged)
        if inventory(target)!=content:
            raise ValueError("checkpoint_integrity")
        return digest

    def bounded_summary(self,project):
        content=inventory(self.path(project))
        return "\n".join(list(content)[:80])[:4000]
