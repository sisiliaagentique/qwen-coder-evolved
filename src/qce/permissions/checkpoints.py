"""Backup points and undo for the agent's writes.

Stored OUTSIDE the workspace (`data/checkpoints/<workspace fingerprint>/`, ignored by Git) so the agent
can neither read nor alter its own backups:
- `journal.jsonl`: one record per change (and per undo), append-only;
- `blobs/<sha256>`: copy of each previous content (content-addressed).

Undoing a change first checks that the file is still in the state the agent left it in:
if it was modified since, the undo is refused (conflict) unless `force=True`.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import ROOT

CHECKPOINTS_DIR = ROOT / "data" / "checkpoints"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_sha(path: Path) -> str | None:
    return sha256_bytes(path.read_bytes()) if path.is_file() else None


def atomic_write(path: Path, data: bytes, mode: int | None = None) -> None:
    """Atomic write: temporary file in the same folder, then rename."""
    fd, tmp = tempfile.mkstemp(prefix=".qce-tmp-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


@dataclass
class Change:
    id: str
    session: str
    ts: str
    op: str                 # mkdir | create | edit | overwrite
    path: str               # relative to the workspace
    before_exists: bool
    before_sha: str | None
    before_mode: int | None
    after_sha: str | None
    undone: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class UndoReport:
    reverted: list[str]
    conflicts: list[str]
    skipped: list[str]


class CheckpointStore:
    def __init__(self, workspace_root: Path, base: Path = CHECKPOINTS_DIR, session: str | None = None) -> None:
        self.root = Path(os.path.realpath(workspace_root))
        key = hashlib.sha256(str(self.root).encode()).hexdigest()[:12]
        self.dir = Path(os.path.realpath(base)) / key  # resolved paths: reliable "outside the workspace" check
        self.blobs = self.dir / "blobs"
        self.journal = self.dir / "journal.jsonl"
        self.blobs.mkdir(parents=True, exist_ok=True)
        if self.root == self.dir or self.root in self.dir.parents:
            raise ValueError("the backup storage must not be inside the workspace")
        (self.dir / "workspace.txt").write_text(str(self.root) + "\n")
        self.session = session or dt.datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]

    # ------------------------------------------------------------------ recording

    def _append(self, rec: dict[str, Any]) -> None:
        with self.journal.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def _store_blob(self, data: bytes) -> str:
        sha = sha256_bytes(data)
        target = self.blobs / sha
        if not target.exists():
            atomic_write(target, data)
        return sha

    def record(self, op: str, real: Path, before: bytes | None, before_mode: int | None, after: bytes | None,
               **extra: Any) -> Change:
        before_sha = self._store_blob(before) if before is not None else None
        ch = Change(
            id="c-" + uuid.uuid4().hex[:8], session=self.session,
            ts=dt.datetime.now().astimezone().isoformat(timespec="seconds"), op=op,
            path=real.relative_to(self.root).as_posix(), before_exists=before is not None,
            before_sha=before_sha, before_mode=before_mode,
            after_sha=sha256_bytes(after) if after is not None else None, extra=extra,
        )
        self._append({"type": "change", **ch.__dict__})
        return ch

    # ------------------------------------------------------------------ reading

    def changes(self) -> list[Change]:
        if not self.journal.exists():
            return []
        out: dict[str, Change] = {}
        for line in self.journal.read_text(encoding="utf-8").splitlines():
            rec = json.loads(line)
            if rec.pop("type") == "change":
                out[rec["id"]] = Change(**rec)
            elif rec.get("target") in out:
                out[rec["target"]].undone = True
        return list(out.values())

    def sessions(self) -> list[str]:
        seen: list[str] = []
        for c in self.changes():
            if c.session not in seen:
                seen.append(c.session)
        return seen

    # ------------------------------------------------------------------ undo

    def undo(self, change_ids: list[str], force: bool = False) -> UndoReport:
        by_id = {c.id: c for c in self.changes()}
        reverted, conflicts, skipped = [], [], []
        # Reverse creation order: undo the most recent first.
        ordered = sorted((by_id[i] for i in change_ids if i in by_id), key=lambda c: list(by_id).index(c.id), reverse=True)
        for c in ordered:
            if c.undone:
                skipped.append(f"{c.id} already undone")
                continue
            real = self.root / c.path
            if c.op == "mkdir":
                if real.is_dir() and not any(real.iterdir()):
                    real.rmdir()
                elif real.is_dir():
                    conflicts.append(f"{c.id} {c.path}/: folder not empty, kept")
                    continue
            else:
                current = file_sha(real)
                if current != c.after_sha and not force:
                    conflicts.append(f"{c.id} {c.path}: modified since the change (use force to overwrite)")
                    continue
                if c.before_exists:
                    assert c.before_sha is not None
                    atomic_write(real, (self.blobs / c.before_sha).read_bytes(), c.before_mode)
                elif real.exists():
                    real.unlink()
            self._append({"type": "undo", "target": c.id, "ts": dt.datetime.now().astimezone().isoformat(timespec="seconds")})
            reverted.append(f"{c.id} {c.op} {c.path}")
        return UndoReport(reverted, conflicts, skipped)

    def undo_session(self, session: str, force: bool = False) -> UndoReport:
        return self.undo([c.id for c in self.changes() if c.session == session], force)

    def undo_last(self, force: bool = False) -> UndoReport:
        pending = [c for c in self.changes() if not c.undone]
        return self.undo([pending[-1].id], force) if pending else UndoReport([], [], ["no change to undo"])
