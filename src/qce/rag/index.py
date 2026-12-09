"""Index RAG local et incrémental d'un workspace (étape 8).

- Stockage hors workspace : `data/rag/<empreinte>.sqlite` (ignoré par Git).
- Fichiers autorisés seulement : politique `Workspace` (confinement, sensibles exclus), dossiers lourds ignorés,
  liens symboliques non suivis, binaires et fichiers > 1 Mo exclus, motifs simples de `.gitignore` respectés.
- Incrémental : un fichier n'est réindexé que si taille, date ou empreinte changent ; fichiers disparus retirés.
- Morceaux : secrets masqués et jetons spéciaux neutralisés AVANT stockage ; FTS5 + vecteur normalisé (float32).
- Recherche : lexicale (BM25), vectorielle (cosinus), hybride (fusion des rangs RRF), reclassement facultatif
  favorisant les identifiants de la question présents dans le morceau.
"""
from __future__ import annotations

import array
import fnmatch
import hashlib
import math
import os
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import ROOT
from ..permissions import SKIP_DIRS, Workspace
from .chunker import Chunk, chunk_text, language_of
from .safety import looks_like_injection, neutralize, redact_secrets

RAG_DIR = ROOT / "data" / "rag"
EMBED_MODEL = "text-embedding-nomic-embed-text-v1.5"
DOC_PREFIX, QUERY_PREFIX = "search_document: ", "search_query: "  # préfixes de tâche de nomic-embed v1.5
MAX_FILE_BYTES = 1_000_000
MAX_DATA_BYTES = 100_000  # JSON / YAML / CSV volumineux = données, pas documentation (config courte conservée)
DATA_LANGS = {"json", "yaml", "csv"}
RRF_K = 60

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, size INTEGER, mtime_ns INTEGER, sha TEXT, chunks INTEGER,
                                  indexed_at REAL);
CREATE TABLE IF NOT EXISTS chunks (id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT NOT NULL, start INTEGER, end_ INTEGER,
                                   lang TEXT, symbol TEXT, text TEXT NOT NULL, injection INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS chunks_path ON chunks(path);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(text, symbol, path, content='chunks', content_rowid='id',
                                                         tokenize="unicode61 tokenchars '_'");
CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
  INSERT INTO chunks_fts(rowid, text, symbol, path) VALUES (new.id, new.text, new.symbol, new.path); END;
CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
  INSERT INTO chunks_fts(chunks_fts, rowid, text, symbol, path) VALUES ('delete', old.id, old.text, old.symbol, old.path); END;
CREATE TABLE IF NOT EXISTS vectors (chunk_id INTEGER PRIMARY KEY REFERENCES chunks(id) ON DELETE CASCADE, vec BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


@dataclass
class Hit:
    chunk_id: int
    path: str
    start: int
    end: int
    lang: str
    symbol: str
    text: str
    injection: bool
    score: float = 0.0
    ranks: dict[str, int] = field(default_factory=dict)

    @property
    def cite(self) -> str:
        return f"{self.path}:{self.start}-{self.end}"


@dataclass
class IndexStats:
    files_seen: int = 0
    files_indexed: int = 0
    files_unchanged: int = 0
    files_removed: int = 0
    files_skipped: int = 0
    chunks_added: int = 0
    secrets_masked: int = 0
    injections_flagged: int = 0
    duration_s: float = 0.0
    embed_s: float = 0.0


def _gitignore_patterns(root: Path) -> list[str]:
    p = root / ".gitignore"
    if not p.is_file():
        return []
    out = []
    for ln in p.read_text(errors="replace").splitlines():
        ln = ln.strip()
        if ln and not ln.startswith(("#", "!")):
            out.append(ln.rstrip("/"))
    return out


def _ignored(rel: str, patterns: list[str]) -> bool:
    parts = rel.split("/")
    for pat in patterns:
        p = pat.lstrip("/")
        if "/" in p:
            if fnmatch.fnmatch(rel, p) or fnmatch.fnmatch(rel, p + "/*"):
                return True
        elif any(fnmatch.fnmatch(part, p) for part in parts):
            return True
    return False


def _pack(vec: list[float]) -> bytes:
    norm = math.sqrt(sum(x * x for x in vec)) or 1.0
    return array.array("f", (x / norm for x in vec)).tobytes()


def _unpack(blob: bytes) -> array.array:
    a = array.array("f")
    a.frombytes(blob)
    return a


IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}(?:\.[A-Za-z_][A-Za-z0-9_]*)*")


class RagIndex:
    def __init__(self, workspace: Workspace, embedder: Callable[[list[str]], list[list[float]]] | None = None,
                 base: Path = RAG_DIR, exclude: list[str] | None = None) -> None:
        self.ws = workspace
        self.exclude = list(exclude or [])  # motifs glob relatifs supplémentaires (ex. « test/* »)
        self.embedder = embedder
        base.mkdir(parents=True, exist_ok=True)
        base = Path(os.path.realpath(base))
        key = hashlib.sha256(str(workspace.root).encode()).hexdigest()[:16]
        self.path = base / f"{key}.sqlite"
        if workspace.root in self.path.parents:
            raise ValueError("l'index ne doit pas être dans le workspace")
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA secure_delete=ON")
        self.db.executescript(SCHEMA)
        self.db.execute("INSERT OR IGNORE INTO meta VALUES ('workspace', ?)", (str(workspace.root),))
        self.db.commit()
        os.chmod(self.path, 0o600)
        self._vec_cache: tuple[list[int], list[array.array]] | None = None

    def close(self) -> None:
        self.db.close()

    # ------------------------------------------------------------------ fichiers candidats

    def iter_files(self) -> Any:
        root = self.ws.root
        patterns = _gitignore_patterns(root) + self.exclude
        for dirpath, dirnames, files in os.walk(root, followlinks=False):
            rel_dir = Path(dirpath).relative_to(root).as_posix()
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")
                                 and not self.ws.is_sensitive(Path(dirpath, d))
                                 and not _ignored(f"{rel_dir}/{d}".lstrip("./"), patterns))
            for name in sorted(files):
                p = Path(dirpath, name)
                rel = p.relative_to(root).as_posix()
                if p.is_symlink() or self.ws.is_sensitive(p) or _ignored(rel, patterns) or language_of(rel) is None:
                    continue
                yield p, rel

    # ------------------------------------------------------------------ indexation

    def update(self, progress: Callable[[str], None] | None = None, embed: bool = True) -> IndexStats:
        """Indexation incrémentale. `embed=False` : lexical seulement (vecteurs calculés plus tard)."""
        say = progress or (lambda m: None)
        st = IndexStats()
        t0 = time.perf_counter()
        known = {r["path"]: r for r in self.db.execute("SELECT * FROM files")}
        seen: set[str] = set()
        pending: list[tuple[int, str]] = []
        for p, rel in self.iter_files():
            st.files_seen += 1
            seen.add(rel)
            try:
                s = p.stat()
                if s.st_size > MAX_FILE_BYTES or (language_of(rel) in DATA_LANGS and s.st_size > MAX_DATA_BYTES):
                    st.files_skipped += 1
                    continue
                old = known.get(rel)
                if old and old["size"] == s.st_size and old["mtime_ns"] == s.st_mtime_ns:
                    st.files_unchanged += 1
                    continue
                data = p.read_bytes()
                if b"\0" in data[:8192]:
                    st.files_skipped += 1
                    continue
                sha = hashlib.sha256(data).hexdigest()
                if old and old["sha"] == sha:
                    self.db.execute("UPDATE files SET mtime_ns = ?, size = ? WHERE path = ?", (s.st_mtime_ns, s.st_size, rel))
                    st.files_unchanged += 1
                    continue
                text = data.decode("utf-8", errors="replace")
            except OSError:
                st.files_skipped += 1
                continue
            self.db.execute("DELETE FROM chunks WHERE path = ?", (rel,))
            chunks = chunk_text(rel, text)
            for c in chunks:
                body, n = redact_secrets(c.text)
                body = neutralize(body)
                inj = looks_like_injection(c.text)
                st.secrets_masked += n
                st.injections_flagged += inj
                cur = self.db.execute("INSERT INTO chunks(path, start, end_, lang, symbol, text, injection) VALUES (?,?,?,?,?,?,?)",
                                      (rel, c.start, c.end, c.lang, c.symbol, body, int(inj)))
                pending.append((int(cur.lastrowid or 0), f"{rel} {c.symbol}\n{body}"))
            self.db.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?)", (rel, s.st_size, s.st_mtime_ns, sha, len(chunks), time.time()))
            st.files_indexed += 1
            st.chunks_added += len(chunks)
            if st.files_indexed % 50 == 0:
                self.db.commit()
                say(f"{st.files_indexed} fichiers indexés, {st.chunks_added} morceaux")
        for rel in set(known) - seen:
            self.db.execute("DELETE FROM chunks WHERE path = ?", (rel,))
            self.db.execute("DELETE FROM files WHERE path = ?", (rel,))
            st.files_removed += 1
        self.db.commit()
        if embed:
            st.embed_s = self._embed_missing(say)
        self._vec_cache = None
        st.duration_s = time.perf_counter() - t0
        return st

    def _embed_missing(self, say: Callable[[str], None], batch: int = 64) -> float:
        if self.embedder is None:
            return 0.0
        rows = self.db.execute("SELECT c.id, c.path, c.symbol, c.text FROM chunks c LEFT JOIN vectors v ON v.chunk_id = c.id "
                               "WHERE v.chunk_id IS NULL ORDER BY c.id").fetchall()
        t0 = time.perf_counter()
        for i in range(0, len(rows), batch):
            part = rows[i:i + batch]
            vecs = self.embedder([DOC_PREFIX + f"{r['path']} {r['symbol']}\n{r['text']}" for r in part])
            self.db.executemany("INSERT OR REPLACE INTO vectors VALUES (?, ?)", [(r["id"], _pack(v)) for r, v in zip(part, vecs)])
            self.db.commit()
            done = min(i + batch, len(rows))
            if done % (batch * 10) == 0 or done == len(rows):
                rate = done / max(1e-6, time.perf_counter() - t0)
                say(f"embeddings : {done}/{len(rows)} ({rate:.0f}/s)")
        return time.perf_counter() - t0

    def clear(self) -> None:
        self.db.executescript("DELETE FROM vectors; DELETE FROM chunks; DELETE FROM files;")
        self.db.execute("INSERT INTO chunks_fts(chunks_fts) VALUES ('rebuild')")
        self.db.commit()
        self.db.execute("VACUUM")
        self._vec_cache = None

    def stats(self) -> dict[str, Any]:
        one = lambda q: self.db.execute(q).fetchone()[0]  # noqa: E731
        langs = {r[0]: r[1] for r in self.db.execute("SELECT lang, COUNT(*) FROM chunks GROUP BY lang ORDER BY 2 DESC")}
        return {"files": one("SELECT COUNT(*) FROM files"), "chunks": one("SELECT COUNT(*) FROM chunks"),
                "vectors": one("SELECT COUNT(*) FROM vectors"), "injection_flagged": one("SELECT COUNT(*) FROM chunks WHERE injection = 1"),
                "languages": langs, "db_bytes": self.path.stat().st_size, "path": str(self.path)}

    # ------------------------------------------------------------------ recherche

    def _hit(self, r: sqlite3.Row) -> Hit:
        return Hit(r["id"], r["path"], r["start"], r["end_"], r["lang"], r["symbol"], r["text"], bool(r["injection"]))

    def lexical(self, query: str, limit: int = 30) -> list[Hit]:
        terms = {t for t in re.findall(r"[\w.]+", query.lower()) if len(t) > 2}
        terms |= {p for t in list(terms) for p in t.split(".") if len(p) > 2}
        if not terms:
            return []
        fts = " OR ".join(f'"{t}"' for t in sorted(terms))
        try:
            rows = self.db.execute("SELECT c.* FROM chunks_fts f JOIN chunks c ON c.id = f.rowid WHERE chunks_fts MATCH ? "
                                   "ORDER BY bm25(chunks_fts, 1.0, 4.0, 2.0) LIMIT ?", (fts, limit)).fetchall()
        except sqlite3.OperationalError:
            return []
        return [self._hit(r) for r in rows]

    def _vectors(self) -> tuple[list[int], list[array.array]]:
        if self._vec_cache is None:
            ids, vecs = [], []
            for r in self.db.execute("SELECT chunk_id, vec FROM vectors"):
                ids.append(r[0])
                vecs.append(_unpack(r[1]))
            self._vec_cache = (ids, vecs)
        return self._vec_cache

    def vector(self, query: str, limit: int = 30) -> list[Hit]:
        if self.embedder is None:
            return []
        ids, vecs = self._vectors()
        if not ids:
            return []
        q = _unpack(_pack(self.embedder([QUERY_PREFIX + query])[0]))
        scores = [sum(a * b for a, b in zip(q, v)) for v in vecs]
        top = sorted(range(len(ids)), key=scores.__getitem__, reverse=True)[:limit]
        rows = {r["id"]: r for r in self.db.execute(
            f"SELECT * FROM chunks WHERE id IN ({','.join('?' * len(top))})", [ids[i] for i in top])}
        out = []
        for i in top:
            h = self._hit(rows[ids[i]])
            h.score = scores[i]
            out.append(h)
        return out

    def definitions(self, query: str, limit: int = 3) -> list[Hit]:
        """Morceaux qui DÉFINISSENT un identifiant de la question (X =, #define X, def/class/function/fn X…)."""
        idents = [i for i in dict.fromkeys(IDENT_RE.findall(query))
                  if ("_" in i or any(c.isupper() for c in i[1:]) or i.isupper()) and len(i) > 3]
        out: list[Hit] = []
        for ident in idents[:4]:
            name = ident.split(".")[-1]
            rx = re.compile(rf"(?m)^\s*(?:#\s*define\s+{re.escape(name)}\b|(?:export\s+)?(?:pub(?:\([^)]*\))?\s+)?"
                            rf"(?:const|let|var|static|final|readonly)?\s*{re.escape(name)}\s*(?::[^=\n]*)?=(?!=)|"
                            rf"(?:async\s+)?def\s+{re.escape(name)}\b|class\s+{re.escape(name)}\b|function\*?\s+{re.escape(name)}\b|"
                            rf"(?:pub\s+)?(?:fn|struct|enum|trait|type)\s+{re.escape(name)}\b)")
            try:
                rows = self.db.execute("SELECT c.* FROM chunks_fts f JOIN chunks c ON c.id = f.rowid WHERE chunks_fts MATCH ? "
                                       "LIMIT 200", (f'"{name}"',)).fetchall()
            except sqlite3.OperationalError:
                continue
            for r in rows:
                if rx.search(r["text"]) and all(h.chunk_id != r["id"] for h in out):
                    out.append(self._hit(r))
                    break
        return out[:limit]

    def search(self, query: str, k: int = 5, mode: str = "hybrid", rerank: bool = False) -> list[Hit]:
        """mode : lexical | vector | hybrid. RRF : score = Σ 1 / (60 + rang). Les définitions exactes des identifiants
        cités passent en tête. `rerank` (bonus d'identifiants) : mesuré moins bon à l'étape 8, désactivé par défaut."""
        lists: dict[str, list[Hit]] = {}
        if mode in ("lexical", "hybrid"):
            lists["lexical"] = self.lexical(query)
        if mode in ("vector", "hybrid"):
            lists["vector"] = self.vector(query)
        fused: dict[int, Hit] = {}
        for name, hits in lists.items():
            for rank, h in enumerate(hits, 1):
                cur = fused.setdefault(h.chunk_id, h)
                cur.ranks[name] = rank
                cur.score = sum(1.0 / (RRF_K + r) for r in cur.ranks.values())
        ranked = sorted(fused.values(), key=lambda h: h.score, reverse=True)
        if rerank:
            idents = {i.lower() for i in IDENT_RE.findall(query) if ("_" in i or "." in i or any(c.isupper() for c in i[1:]))}
            for h in ranked:
                body = (h.text + " " + h.symbol + " " + h.path).lower()
                h.score += 0.02 * sum(1 for i in idents if i in body) + (0.03 if h.symbol.lower() in idents else 0.0)
            ranked.sort(key=lambda h: h.score, reverse=True)
        defs = self.definitions(query)
        for d in defs:
            d.score = 1.0 + d.score
            d.ranks["definition"] = 1
        ranked = defs + [h for h in ranked if h.chunk_id not in {d.chunk_id for d in defs}]
        # Diversité : au plus 2 morceaux par fichier (3 pour le fichier le mieux classé) dans le top-k.
        out: list[Hit] = []
        per_file: dict[str, int] = {}
        top_path = ranked[0].path if ranked else ""
        for h in ranked:
            if per_file.get(h.path, 0) >= (3 if h.path == top_path else 2):
                continue
            per_file[h.path] = per_file.get(h.path, 0) + 1
            out.append(h)
            if len(out) >= k:
                break
        return out


