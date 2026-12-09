"""Per-workspace persistent memory (step 7) — SQLite + FTS5.

- One database per workspace: `data/memory/<workspace fingerprint>.sqlite` (OUTSIDE the workspace, ignored by Git);
  the agent can neither read nor modify this file with its tools.
- Kinds: preference, decision, task, summary, fact. Provenance required (who, from where, when).
- Deduplication on normalized content; expiry configurable per kind (or per memory item).
- Never a secret: any content that looks like a key, a token, a password or a private key is refused.
- Real erasure: `PRAGMA secure_delete=ON` (freed pages overwritten), full-text index updated,
  `VACUUM` after a full erase; verifiable in the raw file.
- Operation log (`memory_log`) without the content of memory items.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ..config import ROOT
from .secrets import find_secrets

MEMORY_DIR = ROOT / "data" / "memory"
KINDS = ("preference", "decision", "task", "summary", "fact")
SOURCES = ("user", "agent", "import")
# Default lifetime (days); None = permanent.
DEFAULT_TTL_DAYS: dict[str, int | None] = {"preference": None, "decision": None, "task": 90, "summary": 30, "fact": 180}
MAX_CONTENT = 2000

SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL CHECK (kind IN ('preference','decision','task','summary','fact')),
    content TEXT NOT NULL,
    content_hash TEXT NOT NULL UNIQUE,
    tags TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','done')),
    pinned INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL CHECK (source IN ('user','agent','import')),
    provenance TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    expires_at TEXT,
    seen_count INTEGER NOT NULL DEFAULT 1
);
CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(content, tags, content='memories', content_rowid='id');
CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
    INSERT INTO memories_fts(rowid, content, tags) VALUES (new.id, new.content, new.tags);
END;
CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, content, tags) VALUES ('delete', old.id, old.content, old.tags);
END;
CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, content, tags) VALUES ('delete', old.id, old.content, old.tags);
    INSERT INTO memories_fts(rowid, content, tags) VALUES (new.id, new.content, new.tags);
END;
CREATE TABLE IF NOT EXISTS memory_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    action TEXT NOT NULL,
    memory_id INTEGER,
    details TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class MemError(Exception):
    """Memory operation refused or invalid (message meant for the user or the model)."""


class SecretRefused(MemError):
    """The content looks like a secret: it is never remembered."""


@dataclass
class Memory:
    id: int
    kind: str
    content: str
    tags: str
    status: str
    pinned: bool
    source: str
    provenance: str
    created_at: str
    updated_at: str
    expires_at: str | None
    seen_count: int

    def line(self) -> str:
        flags = ("📌 " if self.pinned else "") + ("✔ " if self.status == "done" else "")
        exp = f" (expire {self.expires_at[:10]})" if self.expires_at else ""
        tags = f" [{self.tags}]" if self.tags else ""
        return f"#{self.id:<4} {self.kind:<10} {flags}{self.content}{tags} — {self.source}, {self.created_at[:16]}{exp}"


def now() -> dt.datetime:
    return dt.datetime.now().astimezone()


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFKD", text.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"[^\w\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def parse_ttl(value: str | int | None) -> int | None:
    """\"7d\", \"12h\", \"30\" (days), \"never\" or None (kind default)."""
    if value is None:
        return None
    if isinstance(value, int):
        return value
    v = value.strip().lower()
    if v in {"never", "jamais", "0"}:
        return 0
    m = re.fullmatch(r"(\d+)\s*([dhj]?)", v)
    if not m:
        raise MemError(f"invalid lifetime: {value} (e.g. 7d, 12h, never)")
    n = int(m.group(1))
    return n if m.group(2) in ("", "d", "j") else -n  # negative = hours


def _expiry(kind: str, ttl: int | None) -> str | None:
    days = DEFAULT_TTL_DAYS[kind] if ttl is None else ttl
    if not days:
        return None
    delta = dt.timedelta(hours=-days) if days < 0 else dt.timedelta(days=days)
    return (now() + delta).isoformat(timespec="seconds")


class MemoryStore:
    def __init__(self, workspace_root: Path, base: Path = MEMORY_DIR) -> None:
        self.workspace = Path(os.path.realpath(workspace_root))
        key = hashlib.sha256(str(self.workspace).encode()).hexdigest()[:16]
        base.mkdir(parents=True, exist_ok=True)
        base = Path(os.path.realpath(base))  # comparison on resolved paths (symbolic links)
        self.path = base / f"{key}.sqlite"
        if self.workspace == base or self.workspace in self.path.parents:
            raise ValueError("the memory database must not be inside the workspace")
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA secure_delete=ON")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)
        self.db.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('workspace', ?)", (str(self.workspace),))
        self.db.commit()
        os.chmod(self.path, 0o600)
        self.purge_expired()

    def close(self) -> None:
        self.db.close()

    # ------------------------------------------------------------------ journal

    def _log(self, action: str, memory_id: int | None = None, **details: Any) -> None:
        self.db.execute("INSERT INTO memory_log(ts, action, memory_id, details) VALUES (?, ?, ?, ?)",
                        (now().isoformat(timespec="seconds"), action, memory_id, json.dumps(details, ensure_ascii=False)))

    # ------------------------------------------------------------------ writing

    def add(self, kind: str, content: str, source: str = "user", provenance: str = "", tags: str = "",
            ttl_days: int | None = None, pinned: bool = False) -> tuple[Memory, bool]:
        """Adds a memory item. Returns (item, created). Duplicate → existing item refreshed, created=False."""
        if kind not in KINDS:
            raise MemError(f"unknown kind: {kind} (kinds: {', '.join(KINDS)})")
        if source not in SOURCES:
            raise MemError(f"unknown source: {source}")
        content = content.strip()
        if not content:
            raise MemError("empty content")
        if len(content) > MAX_CONTENT:
            raise MemError(f"content too long ({len(content)} > {MAX_CONTENT} characters): summarize it")
        hits = find_secrets(content + " " + tags)
        if hits:
            self._log("secret_refused", None, kind=kind, source=source, patterns=hits)
            self.db.commit()
            raise SecretRefused(f"content refused: looks like a secret ({', '.join(hits)}). Secrets are never remembered.")
        norm = normalize(content)
        h = hashlib.sha256(f"{kind}:{norm}".encode()).hexdigest()
        ts = now().isoformat(timespec="seconds")
        existing = self.db.execute("SELECT * FROM memories WHERE content_hash = ?", (h,)).fetchone()
        if existing:
            merged = ",".join(sorted({t for t in (existing["tags"] + "," + tags).split(",") if t.strip()}))
            self.db.execute("UPDATE memories SET seen_count = seen_count + 1, updated_at = ?, tags = ? WHERE id = ?",
                            (ts, merged, existing["id"]))
            self._log("duplicate", existing["id"], source=source)
            self.db.commit()
            return self.get(existing["id"]), False
        cur = self.db.execute(
            "INSERT INTO memories(kind, content, content_hash, tags, pinned, source, provenance, created_at, updated_at, expires_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (kind, content, h, ",".join(t.strip() for t in tags.split(",") if t.strip()), int(pinned), source,
             provenance, ts, ts, _expiry(kind, ttl_days)))
        mid = int(cur.lastrowid or 0)
        self._log("add", mid, kind=kind, source=source, provenance=provenance)
        self.db.commit()
        return self.get(mid), True

    def update(self, mid: int, content: str | None = None, tags: str | None = None, status: str | None = None,
               pinned: bool | None = None, ttl_days: int | None = None, kind: str | None = None) -> Memory:
        m = self.get(mid)
        fields: dict[str, Any] = {}
        if content is not None:
            content = content.strip()
            if not content or len(content) > MAX_CONTENT:
                raise MemError("content empty or too long")
            if find_secrets(content):
                raise SecretRefused("content refused: looks like a secret")
            fields["content"] = content
            fields["content_hash"] = hashlib.sha256(f"{kind or m.kind}:{normalize(content)}".encode()).hexdigest()
        if kind is not None:
            if kind not in KINDS:
                raise MemError(f"unknown kind: {kind}")
            fields["kind"] = kind
            fields.setdefault("content_hash", hashlib.sha256(f"{kind}:{normalize(m.content)}".encode()).hexdigest())
        if tags is not None:
            if find_secrets(tags):
                raise SecretRefused("tags refused: they look like a secret")
            fields["tags"] = ",".join(t.strip() for t in tags.split(",") if t.strip())
        if status is not None:
            if status not in ("active", "done"):
                raise MemError("status: active or done")
            fields["status"] = status
        if pinned is not None:
            fields["pinned"] = int(pinned)
        if ttl_days is not None:
            fields["expires_at"] = _expiry(fields.get("kind", m.kind), ttl_days)
        if not fields:
            return m
        fields["updated_at"] = now().isoformat(timespec="seconds")
        try:
            self.db.execute(f"UPDATE memories SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?",
                            (*fields.values(), mid))
        except sqlite3.IntegrityError:
            raise MemError("an identical memory item already exists") from None
        self._log("edit", mid, fields=sorted(k for k in fields if k != "updated_at"))
        self.db.commit()
        return self.get(mid)

    def delete(self, mid: int) -> None:
        self.get(mid)
        self.db.execute("DELETE FROM memories WHERE id = ?", (mid,))
        self._log("delete", mid)
        self.db.commit()
        self.compact()  # full-text index and file rebuilt: no trace of the erased content

    def clear(self, kind: str | None = None) -> int:
        q, args = ("DELETE FROM memories WHERE kind = ?", (kind,)) if kind else ("DELETE FROM memories", ())
        n = self.db.execute(q, args).rowcount
        self._log("erase", None, kind=kind or "all", count=n)
        self.db.commit()
        self.compact()
        return n

    def compact(self) -> None:
        """Rebuilds the full-text index and the file: no trace of erased memory items remains."""
        self.db.execute("INSERT INTO memories_fts(memories_fts) VALUES ('rebuild')")
        self.db.commit()
        self.db.execute("VACUUM")

    def purge_expired(self) -> int:
        n = self.db.execute("DELETE FROM memories WHERE expires_at IS NOT NULL AND expires_at < ?",
                            (now().isoformat(timespec="seconds"),)).rowcount
        if n:
            self._log("expiry", None, count=n)
        self.db.commit()
        return n

    # ------------------------------------------------------------------ reading

    def _row(self, r: sqlite3.Row) -> Memory:
        d = dict(r)
        d.pop("content_hash", None)
        d["pinned"] = bool(d["pinned"])
        return Memory(**d)

    def get(self, mid: int) -> Memory:
        r = self.db.execute("SELECT * FROM memories WHERE id = ?", (mid,)).fetchone()
        if r is None:
            raise MemError(f"memory item #{mid} not found")
        return self._row(r)

    def list(self, kind: str | None = None, status: str | None = None, limit: int = 200) -> list[Memory]:
        q = "SELECT * FROM memories WHERE 1=1"
        args: list[Any] = []
        if kind:
            q += " AND kind = ?"
            args.append(kind)
        if status:
            q += " AND status = ?"
            args.append(status)
        q += " ORDER BY pinned DESC, updated_at DESC, id DESC LIMIT ?"
        args.append(limit)
        return [self._row(r) for r in self.db.execute(q, args)]

    def search(self, query: str, limit: int = 10, kind: str | None = None) -> list[Memory]:
        terms = [t for t in normalize(query).split() if len(t) > 1]
        if not terms:
            return []
        fts = " OR ".join(f'"{t}"*' for t in terms)
        q = ("SELECT m.* FROM memories_fts f JOIN memories m ON m.id = f.rowid WHERE memories_fts MATCH ?"
             + (" AND m.kind = ?" if kind else "") + " ORDER BY bm25(memories_fts), m.pinned DESC LIMIT ?")
        args: list[Any] = [fts] + ([kind] if kind else []) + [limit]
        try:
            return [self._row(r) for r in self.db.execute(q, args)]
        except sqlite3.OperationalError:
            return []

    def log(self, limit: int = 50) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.execute("SELECT * FROM memory_log ORDER BY id DESC LIMIT ?", (limit,))]

    # ------------------------------------------------------------------ export / import

    def export(self) -> dict[str, Any]:
        return {"format": "qce-memory/1", "workspace": str(self.workspace), "exported_at": now().isoformat(timespec="seconds"),
                "memories": [asdict(m) for m in self.list(limit=100_000)]}

    def export_markdown(self) -> str:
        lines = [f"# Project memory `{self.workspace.name}`", ""]
        for kind in KINDS:
            items = self.list(kind=kind, limit=100_000)
            if items:
                lines += [f"## {kind}", ""] + [f"- #{m.id} {m.content}" + (f" _(tags: {m.tags})_" if m.tags else "")
                                                  + f" — {m.source}, {m.created_at[:10]}" for m in items] + [""]
        return "\n".join(lines)

    def import_(self, data: dict[str, Any]) -> tuple[int, int, int]:
        """Imports an export. Returns (added, duplicates, refused)."""
        if data.get("format") != "qce-memory/1":
            raise MemError("unknown import format")
        added = dup = refused = 0
        for m in data.get("memories", []):
            try:
                _, created = self.add(m["kind"], m["content"], source="import",
                                      provenance=f"import ({m.get('source', '?')} : {m.get('provenance', '')})"[:200],
                                      tags=m.get("tags", ""), pinned=bool(m.get("pinned")))
                added += created
                dup += not created
            except MemError:
                refused += 1
        return added, dup, refused

    # ------------------------------------------------------------------ context for the agent

    def context_block(self, query: str = "", budget_chars: int = 1200) -> str:
        """Memory items to inject into the prompt: preferences and decisions (pinned first), then relevant ones."""
        chosen: list[Memory] = []
        seen: set[int] = set()
        for m in self.list(kind="preference") + self.list(kind="decision") + (self.search(query, limit=8) if query else []):
            if m.id in seen or (m.kind == "task" and m.status == "done"):
                continue
            seen.add(m.id)
            chosen.append(m)
        out, used = [], 0
        for m in chosen:
            line = f"- [{m.kind} #{m.id}, {m.source}, {m.created_at[:10]}] {m.content}"
            if used + len(line) > budget_chars:
                break
            out.append(line)
            used += len(line)
        return "\n".join(out)
