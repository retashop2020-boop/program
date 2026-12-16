from __future__ import annotations
import hashlib, os, stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any

class ArtifactReadError(ValueError):
    """Unsafe or unreadable release artifact."""

@dataclass(frozen=True)
class VerifiedArtifact:
    artifact_id: str
    path: str
    sha256: str
    content: bytes

def _validate_relative_artifact_path(value: Any) -> tuple[str, ...]:
    if not isinstance(value,str) or not value or "\x00" in value or value.startswith("/") or "\\" in value:
        raise ArtifactReadError("Artifact path must be normalized relative POSIX syntax")
    parts=value.split("/")
    if any(p in {"",".",".."} for p in parts) or ":" in parts[0]:
        raise ArtifactReadError("Artifact path contains unsafe component")
    return tuple(parts)

class ArtifactReader:
    """Read under a pinned POSIX root without following symlinks."""
    def __init__(self, release_root: str | os.PathLike[str]):
        if os.name!="posix" or not hasattr(os,"O_NOFOLLOW"):
            raise ArtifactReadError("Secure reader requires POSIX O_NOFOLLOW")
        root=Path(release_root)
        if not root.is_absolute() or any(p in {".",".."} for p in root.parts[1:]):
            raise ArtifactReadError("Release root must be absolute and normalized")
        flags=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|getattr(os,"O_CLOEXEC",0)
        fd=os.open("/",flags)
        try:
            for part in root.parts[1:]:
                nxt=os.open(part,flags,dir_fd=fd); os.close(fd); fd=nxt
            self._root_fd=fd
        except OSError as exc:
            os.close(fd); raise ArtifactReadError(f"Cannot securely open release root: {exc}") from exc
        self._closed=False
    def close(self):
        if not self._closed: os.close(self._root_fd); self._closed=True
    def __enter__(self):
        if self._closed: raise ArtifactReadError("Reader is closed")
        return self
    def __exit__(self,*_): self.close()
    def list_files(self) -> tuple[str,...]:
        if self._closed: raise ArtifactReadError("Reader is closed")
        found=[]
        flags=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|getattr(os,"O_CLOEXEC",0)
        def walk(fd,prefix):
            for name in sorted(os.listdir(fd)):
                rel=f"{prefix}/{name}" if prefix else name
                if name in {"",".",".."} or "/" in name or "\\" in name or "\x00" in name:
                    raise ArtifactReadError("Invalid filesystem entry name")
                try: info=os.stat(name,dir_fd=fd,follow_symlinks=False)
                except OSError as exc: raise ArtifactReadError(f"Cannot inspect {rel}: {exc}") from exc
                if stat.S_ISLNK(info.st_mode): raise ArtifactReadError(f"Symlink found: {rel}")
                if stat.S_ISDIR(info.st_mode):
                    try: child=os.open(name,flags,dir_fd=fd)
                    except OSError as exc: raise ArtifactReadError(f"Cannot open directory {rel}: {exc}") from exc
                    try:
                        opened=os.fstat(child)
                        if (opened.st_dev,opened.st_ino)!=(info.st_dev,info.st_ino):
                            raise ArtifactReadError(f"Directory changed during inspection: {rel}")
                        walk(child,rel)
                    finally: os.close(child)
                elif stat.S_ISREG(info.st_mode): found.append(rel)
                else: raise ArtifactReadError(f"Non-regular entry: {rel}")
        walk(self._root_fd,"")
        return tuple(sorted(found))
    def read_raw(self,artifact_id:str,relative_path:str)->VerifiedArtifact:
        if self._closed: raise ArtifactReadError("Reader is closed")
        if not isinstance(artifact_id,str) or not artifact_id: raise ArtifactReadError("Invalid artifact ID")
        parts=_validate_relative_artifact_path(relative_path); fds=[]
        try:
            parent=self._root_fd
            for part in parts[:-1]:
                parent=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|getattr(os,"O_CLOEXEC",0),dir_fd=parent); fds.append(parent)
            fd=os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW|getattr(os,"O_CLOEXEC",0)|getattr(os,"O_NONBLOCK",0),dir_fd=parent); fds.append(fd)
            if not stat.S_ISREG(os.fstat(fd).st_mode): raise ArtifactReadError("Target is not regular file")
            chunks=[]; digest=hashlib.sha256()
            while True:
                chunk=os.read(fd,1024*1024)
                if not chunk: break
                chunks.append(chunk); digest.update(chunk)
            return VerifiedArtifact(artifact_id,relative_path,digest.hexdigest(),b"".join(chunks))
        except ArtifactReadError: raise
        except OSError as exc: raise ArtifactReadError(f"Cannot read {relative_path!r}: {exc}") from exc
        finally:
            for fd in reversed(fds): os.close(fd)
    def read_verified(self,artifact:dict[str,Any])->VerifiedArtifact:
        if not isinstance(artifact,dict): raise ArtifactReadError("Artifact record must be object")
        expected=artifact.get("sha256")
        if not isinstance(expected,str) or len(expected)!=64 or any(c not in "0123456789abcdef" for c in expected):
            raise ArtifactReadError("Invalid SHA-256 digest")
        result=self.read_raw(artifact.get("artifact_id"),artifact.get("path"))
        if result.sha256!=expected: raise ArtifactReadError("Artifact content hash does not match Manifest")
        return result
