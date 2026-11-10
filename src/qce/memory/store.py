"""Mémoire persistante par workspace (étape 7) — SQLite + FTS5.

- Une base par workspace : `data/memory/<empreinte du workspace>.sqlite` (HORS workspace, ignorée par Git) ;
  l'agent ne peut ni lire ni modifier ce fichier avec ses outils.
- Types : preference, decision, task, summary, fact. Provenance obligatoire (qui, d'où, quand).
- Déduplication sur le contenu normalisé ; expiration configurable par type (ou par souvenir).
- Jamais de secret : tout contenu ressemblant à une clé, un jeton, un mot de passe ou une clé privée est refusé.
- Effacement réel : `PRAGMA secure_delete=ON` (pages libérées écrasées), index plein texte mis à jour,
  `VACUUM` après effacement complet ; vérifiable dans le fichier brut.
- Journal des opérations (`memory_log`) sans le contenu des souvenirs.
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
# Durée de vie par défaut (jours) ; None = permanent.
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
    """Opération mémoire refusée ou invalide (message destiné à l'utilisateur ou au modèle)."""


class SecretRefused(MemError):
    """Le contenu ressemble à un secret : il n'est jamais mémorisé."""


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
    """« 7d », « 12h », « 30 » (jours), « never » ou None (défaut du type)."""
    if value is None:
        return None
    if isinstance(value, int):
        return value
    v = value.strip().lower()
    if v in {"never", "jamais", "0"}:
        return 0
    m = re.fullmatch(r"(\d+)\s*([dhj]?)", v)
    if not m:
        raise MemError(f"durée invalide : {value} (ex. 7d, 12h, never)")
    n = int(m.group(1))
    return n if m.group(2) in ("", "d", "j") else -n  # négatif = heures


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
        base = Path(os.path.realpath(base))  # comparaison sur chemins résolus (liens symboliques)
        self.path = base / f"{key}.sqlite"
        if self.workspace == base or self.workspace in self.path.parents:
            raise ValueError("la base mémoire ne doit pas être dans le workspace")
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

    # ------------------------------------------------------------------ écriture

    def add(self, kind: str, content: str, source: str = "user", provenance: str = "", tags: str = "",
            ttl_days: int | None = None, pinned: bool = False) -> tuple[Memory, bool]:
        """Ajoute un souvenir. Renvoie (souvenir, créé). Doublon → souvenir existant rafraîchi, créé=False."""
        if kind not in KINDS:
            raise MemError(f"type inconnu : {kind} (types : {', '.join(KINDS)})")
        if source not in SOURCES:
            raise MemError(f"source inconnue : {source}")
        content = content.strip()
        if not content:
            raise MemError("contenu vide")
        if len(content) > MAX_CONTENT:
            raise MemError(f"contenu trop long ({len(content)} > {MAX_CONTENT} caractères) : résume-le")
        hits = find_secrets(content + " " + tags)
        if hits:
            self._log("refus_secret", None, kind=kind, source=source, motifs=hits)
            self.db.commit()
            raise SecretRefused(f"contenu refusé : ressemble à un secret ({', '.join(hits)}). Les secrets ne sont jamais mémorisés.")
        norm = normalize(content)
        h = hashlib.sha256(f"{kind}:{norm}".encode()).hexdigest()
        ts = now().isoformat(timespec="seconds")
        existing = self.db.execute("SELECT * FROM memories WHERE content_hash = ?", (h,)).fetchone()
        if existing:
            merged = ",".join(sorted({t for t in (existing["tags"] + "," + tags).split(",") if t.strip()}))
            self.db.execute("UPDATE memories SET seen_count = seen_count + 1, updated_at = ?, tags = ? WHERE id = ?",
                            (ts, merged, existing["id"]))
            self._log("doublon", existing["id"], source=source)
            self.db.commit()
            return self.get(existing["id"]), False
        cur = self.db.execute(
            "INSERT INTO memories(kind, content, content_hash, tags, pinned, source, provenance, created_at, updated_at, expires_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (kind, content, h, ",".join(t.strip() for t in tags.split(",") if t.strip()), int(pinned), source,
             provenance, ts, ts, _expiry(kind, ttl_days)))
        mid = int(cur.lastrowid or 0)
        self._log("ajout", mid, kind=kind, source=source, provenance=provenance)
        self.db.commit()
        return self.get(mid), True

    def update(self, mid: int, content: str | None = None, tags: str | None = None, status: str | None = None,
               pinned: bool | None = None, ttl_days: int | None = None, kind: str | None = None) -> Memory:
        m = self.get(mid)
        fields: dict[str, Any] = {}
        if content is not None:
            content = content.strip()
            if not content or len(content) > MAX_CONTENT:
                raise MemError("contenu vide ou trop long")
            if find_secrets(content):
                raise SecretRefused("contenu refusé : ressemble à un secret")
            fields["content"] = content
            fields["content_hash"] = hashlib.sha256(f"{kind or m.kind}:{normalize(content)}".encode()).hexdigest()
        if kind is not None:
            if kind not in KINDS:
                raise MemError(f"type inconnu : {kind}")
            fields["kind"] = kind
            fields.setdefault("content_hash", hashlib.sha256(f"{kind}:{normalize(m.content)}".encode()).hexdigest())
        if tags is not None:
            if find_secrets(tags):
                raise SecretRefused("étiquettes refusées : ressemblent à un secret")
            fields["tags"] = ",".join(t.strip() for t in tags.split(",") if t.strip())
        if status is not None:
            if status not in ("active", "done"):
                raise MemError("statut : active ou done")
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
            raise MemError("un souvenir identique existe déjà") from None
        self._log("modification", mid, champs=sorted(k for k in fields if k != "updated_at"))
        self.db.commit()
        return self.get(mid)

    def delete(self, mid: int) -> None:
        self.get(mid)
        self.db.execute("DELETE FROM memories WHERE id = ?", (mid,))
        self._log("suppression", mid)
        self.db.commit()
        self.compact()  # index plein texte et fichier reconstruits : aucune trace du contenu effacé

    def clear(self, kind: str | None = None) -> int:
        q, args = ("DELETE FROM memories WHERE kind = ?", (kind,)) if kind else ("DELETE FROM memories", ())
        n = self.db.execute(q, args).rowcount
        self._log("effacement", None, kind=kind or "tout", nombre=n)
        self.db.commit()
        self.compact()
        return n

    def compact(self) -> None:
        """Reconstruit l'index plein texte et le fichier : aucune trace des souvenirs effacés ne subsiste."""
        self.db.execute("INSERT INTO memories_fts(memories_fts) VALUES ('rebuild')")
        self.db.commit()
        self.db.execute("VACUUM")

    def purge_expired(self) -> int:
        n = self.db.execute("DELETE FROM memories WHERE expires_at IS NOT NULL AND expires_at < ?",
                            (now().isoformat(timespec="seconds"),)).rowcount
        if n:
            self._log("expiration", None, nombre=n)
        self.db.commit()
        return n

    # ------------------------------------------------------------------ lecture

    def _row(self, r: sqlite3.Row) -> Memory:
        d = dict(r)
        d.pop("content_hash", None)
        d["pinned"] = bool(d["pinned"])
        return Memory(**d)

    def get(self, mid: int) -> Memory:
        r = self.db.execute("SELECT * FROM memories WHERE id = ?", (mid,)).fetchone()
        if r is None:
            raise MemError(f"souvenir #{mid} introuvable")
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
        lines = [f"# Mémoire du projet `{self.workspace.name}`", ""]
        for kind in KINDS:
            items = self.list(kind=kind, limit=100_000)
            if items:
                lines += [f"## {kind}", ""] + [f"- #{m.id} {m.content}" + (f" _(tags : {m.tags})_" if m.tags else "")
                                                  + f" — {m.source}, {m.created_at[:10]}" for m in items] + [""]
        return "\n".join(lines)

    def import_(self, data: dict[str, Any]) -> tuple[int, int, int]:
        """Importe un export. Renvoie (ajoutés, doublons, refusés)."""
        if data.get("format") != "qce-memory/1":
            raise MemError("format d'import inconnu")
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

    # ------------------------------------------------------------------ contexte pour l'agent

    def context_block(self, query: str = "", budget_chars: int = 1200) -> str:
        """Souvenirs à injecter dans le prompt : préférences et décisions (épinglées d'abord), puis pertinents."""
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
