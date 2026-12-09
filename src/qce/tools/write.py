"""Outils d'écriture : chaque appel produit une PROPOSITION (diff), jamais une écriture directe.

Cycle : proposition (diff calculé, rien n'est écrit) → validation humaine obligatoire → application
atomique, après vérification que la cible n'a pas changé depuis la proposition → enregistrement dans le
journal de sauvegardes (annulable).

Interdits : hors workspace, fichiers sensibles, `.git/`, écriture à travers un lien symbolique,
écrasement silencieux (create_file sur un fichier existant sans overwrite=true), fichiers trop gros.
"""
from __future__ import annotations

import difflib
import fnmatch
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..permissions import AccessDenied, Workspace
from ..permissions.checkpoints import Change, CheckpointStore, atomic_write, file_sha, sha256_bytes
from .readonly import Tool, ToolError, suggest_paths

MAX_WRITE_BYTES = 100_000
MAX_DIFF_LINES = 400
LINE_PREFIX_RE = re.compile(r"^\s*\d+\| ?", re.MULTILINE)  # numéros de ligne recopiés depuis read_file


@dataclass
class Proposal:
    tool: str
    op: str                          # mkdir | create | edit | overwrite
    rel: str
    real: Path
    before: bytes | None
    after: bytes | None
    diff: str
    summary: str
    new_dirs: list[Path] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def before_sha(self) -> str | None:
        return sha256_bytes(self.before) if self.before is not None else None


def unified_diff(rel: str, before: bytes | None, after: bytes | None) -> str:
    if before is None and after == b"":
        return f"--- /dev/null\n+++ b/{rel}\n(fichier vide, 0 octet)\n"
    a = before.decode("utf-8", "replace").splitlines(keepends=True) if before is not None else []
    b = after.decode("utf-8", "replace").splitlines(keepends=True) if after is not None else []
    lines = list(difflib.unified_diff(a, b, fromfile="/dev/null" if before is None else f"a/{rel}",
                                      tofile=f"b/{rel}", n=3))
    lines = [ln if ln.endswith("\n") else ln + "\n\\ Pas de fin de ligne\n" for ln in lines]
    if len(lines) > MAX_DIFF_LINES:
        lines = lines[:MAX_DIFF_LINES] + [f"… diff tronqué à l'affichage ({len(lines)} lignes)\n"]
    return "".join(lines)


def closest_region(text: str, needle: str, max_chars: int = 600) -> str:
    """Bloc du fichier le plus proche de `needle` (même nombre de lignes, ±1), avec numéros de ligne."""
    lines = text.splitlines()
    target = [ln.strip() for ln in needle.strip("\n").splitlines()]
    if not lines or not target:
        return ""
    best, best_i, best_n = 0.0, 0, len(target)
    for n in {max(1, len(target) - 1), len(target), len(target) + 1}:
        for i in range(0, max(1, len(lines) - n + 1)):
            window = [ln.strip() for ln in lines[i:i + n]]
            r = difflib.SequenceMatcher(None, "\n".join(window), "\n".join(target), autojunk=False).ratio()
            if r > best:
                best, best_i, best_n = r, i, n
    if best < 0.5:
        return ""
    block = "\n".join(f"{best_i + k + 1:>5}| {lines[best_i + k]}" for k in range(best_n) if best_i + k < len(lines))
    if len(block) > max_chars:
        block = block[:max_chars] + " …"
    return f" Passage le plus proche (lignes {best_i + 1}-{best_i + best_n}, similarité {best:.0%}) :\n{block}\n"


def occurrences(text: str, needle: str, limit: int = 4) -> str:
    """Lignes des occurrences, avec la ligne précédente comme contexte possible."""
    lines = text.splitlines()
    out, start = [], 0
    while len(out) < limit:
        i = text.find(needle, start)
        if i < 0:
            break
        ln = text.count("\n", 0, i) + 1
        prev = lines[ln - 2].strip() if ln >= 2 else "(début du fichier)"
        out.append(f"ligne {ln} (précédée de « {prev[:60]} »)")
        start = i + max(1, len(needle))
    return "; ".join(out)


def _indent(line: str) -> str:
    return line[: len(line) - len(line.lstrip(" \t"))]


def whitespace_tolerant_replace(text: str, old: str, new: str) -> str | None:
    """Remplace un bloc de lignes égal à `old` aux espaces près (début/fin de ligne), s'il est UNIQUE.

    Le nouveau texte est ré-indenté : l'indentation de la première ligne de `old` est remplacée par
    celle du fichier. Renvoie le texte modifié, None si aucune correspondance, « AMBIGU:n » si n > 1.
    """
    old_lines = [ln for ln in old.strip("\n").split("\n")]
    if not any(ln.strip() for ln in old_lines):
        return None
    lines = text.splitlines(keepends=True)
    n = len(old_lines)
    hits = [i for i in range(len(lines) - n + 1)
            if all(lines[i + j].strip() == old_lines[j].strip() for j in range(n))]
    if not hits:
        return None
    if len(hits) > 1:
        return f"AMBIGU:{len(hits)}"
    i = hits[0]
    file_indent, old_indent = _indent(lines[i]), _indent(old_lines[0])
    out = []
    for ln in new.strip("\n").split("\n"):
        if ln.startswith(old_indent):
            out.append(file_indent + ln[len(old_indent):] if ln.strip() else "")
        else:
            out.append(file_indent + ln.lstrip(" \t") if ln.strip() else "")
    block = "".join(lines[i:i + n])
    newline = "\n" if block.endswith("\n") else ""
    return "".join(lines[:i]) + "\n".join(out) + newline + "".join(lines[i + n:])


class WriteTools:
    def __init__(self, ws: Workspace, store: CheckpointStore, protected: list[str] | None = None) -> None:
        self.ws = ws
        self.store = store
        self.protected = list(protected or [])  # motifs glob relatifs (ex. tests en mode correction)
        self.applied: list[Change] = []

    # ------------------------------------------------------------------ cible

    def _target(self, path: str) -> tuple[Path, str]:
        if not path or "\0" in path:
            raise ToolError("chemin vide ou invalide")
        raw = Path(path)
        candidate = raw if raw.is_absolute() else self.ws.root / raw
        # Pas d'écriture à travers un lien symbolique (même interne) : la cible doit être explicite.
        probe = candidate
        while True:
            if probe.is_symlink():
                raise AccessDenied(f"écriture à travers un lien symbolique refusée : {path}")
            if probe.parent == probe or probe == self.ws.root:
                break
            probe = probe.parent
        real = self.ws.resolve(path)  # confinement + fichiers sensibles
        rel = self.ws.rel(real)
        if rel == "." or rel.split("/")[0] == ".git" or "/.git/" in f"/{rel}/":
            raise AccessDenied(f"écriture interdite dans {rel}")
        if any(fnmatch.fnmatch(rel, pat) for pat in self.protected):
            raise AccessDenied(f"{rel} est protégé dans ce mode (fichiers de test) : corrige le code, pas les tests")
        return real, rel

    def _missing_dirs(self, d: Path) -> list[Path]:
        missing: list[Path] = []
        while not d.exists():
            missing.append(d)
            d = d.parent
        if not d.is_dir():
            raise ToolError(f"{self.ws.rel(d)} existe et n'est pas un dossier")
        return list(reversed(missing))

    # ------------------------------------------------------------------ propositions

    def create_directory(self, path: str) -> Proposal | str:
        real, rel = self._target(path)
        if real.is_dir():
            return f"le dossier {rel}/ existe déjà (aucun changement)"
        if real.exists():
            raise ToolError(f"{rel} existe déjà et n'est pas un dossier")
        dirs = self._missing_dirs(real)
        listing = "".join(f"+ {self.ws.rel(d)}/\n" for d in dirs)
        return Proposal("create_directory", "mkdir", rel, real, None, None, listing, f"créer le dossier {rel}/", new_dirs=dirs)

    def create_file(self, path: str, content: str, overwrite: bool = False) -> Proposal:
        real, rel = self._target(path)
        data = content.encode("utf-8")
        if len(data) > MAX_WRITE_BYTES:
            raise ToolError(f"contenu trop volumineux ({len(data)} o > {MAX_WRITE_BYTES} o)")
        if real.is_dir():
            raise ToolError(f"{rel} est un dossier")
        before = real.read_bytes() if real.exists() else None
        if before is not None and not overwrite:
            raise ToolError(f"{rel} existe déjà : utilise edit_file pour le modifier, ou overwrite=true pour le "
                            "remplacer entièrement (diff complet soumis à validation)")
        if before == data:
            raise ToolError(f"{rel} contient déjà exactement ce contenu")
        dirs = self._missing_dirs(real.parent)
        op = "overwrite" if before is not None else "create"
        n = content.count("\n") + (0 if content.endswith("\n") or not content else 1)
        summary = f"{'remplacer' if before is not None else 'créer'} {rel} ({n} lignes)"
        return Proposal("create_file", op, rel, real, before, data, unified_diff(rel, before, data), summary, new_dirs=dirs)

    def edit_file(self, path: str, old_text: str, new_text: str, replace_all: bool = False) -> Proposal:
        real, rel = self._target(path)
        if not real.is_file():
            raise ToolError(f"fichier introuvable : {rel}{suggest_paths(self.ws, rel) or ' (utilise create_file pour le créer)'}")
        before = real.read_bytes()
        text = before.decode("utf-8")
        notes: list[str] = []
        if not old_text:
            raise ToolError("old_text vide : copie exactement le passage à remplacer")
        count = text.count(old_text)
        if count == 0 and LINE_PREFIX_RE.search(old_text):
            # Tolérance : le modèle a recopié les numéros de ligne de read_file.
            old_text = LINE_PREFIX_RE.sub("", old_text)
            new_text = LINE_PREFIX_RE.sub("", new_text)
            count = text.count(old_text)
            notes.append("numéros de ligne retirés de old_text/new_text")
        if count == 0:
            fuzzy = whitespace_tolerant_replace(text, old_text, new_text)
            if isinstance(fuzzy, str) and fuzzy.startswith("AMBIGU:"):
                raise ToolError(f"old_text correspond (aux espaces près) à {fuzzy[7:]} endroits de {rel} : ajoute du contexte")
            if fuzzy is None:
                raise ToolError(f"old_text introuvable dans {rel}.{closest_region(text, old_text)} Copie le passage "
                                "exact, ou utilise replace_lines avec les numéros de ligne")
            after_text = fuzzy
            notes.append("correspondance tolérante aux espaces : indentation du nouveau texte ajustée (vérifie le diff)")
            data = after_text.encode("utf-8")
            summary = f"modifier {rel} (1 remplacement, correspondance tolérante aux espaces)"
            return Proposal("edit_file", "edit", rel, real, before, data, unified_diff(rel, before, data), summary, notes=notes)
        if count > 1 and not replace_all:
            raise ToolError(f"old_text apparaît {count} fois dans {rel} : {occurrences(text, old_text)}. Ajoute une "
                            "ligne voisine dans old_text pour le rendre unique, ou utilise insert_lines avec un numéro de ligne")
        after_text = text.replace(old_text, new_text) if replace_all else text.replace(old_text, new_text, 1)
        if after_text == text:
            raise ToolError("aucun changement (old_text identique à new_text)")
        data = after_text.encode("utf-8")
        if len(data) > MAX_WRITE_BYTES:
            raise ToolError(f"fichier résultant trop volumineux ({len(data)} o)")
        summary = f"modifier {rel} ({count if replace_all else 1} remplacement(s))"
        return Proposal("edit_file", "edit", rel, real, before, data, unified_diff(rel, before, data), summary, notes=notes)

    def insert_lines(self, path: str, after_line: int, text: str) -> Proposal:
        """Insère `text` après la ligne `after_line` (0 = début du fichier), numéros tels que lus par read_file."""
        real, rel = self._target(path)
        if not real.is_file():
            raise ToolError(f"fichier introuvable : {rel}{suggest_paths(self.ws, rel)}")
        before = real.read_bytes()
        lines = before.decode("utf-8").splitlines(keepends=True)
        if not 0 <= after_line <= len(lines):
            raise ToolError(f"after_line doit être entre 0 et {len(lines)} (le fichier a {len(lines)} lignes)")
        if not text.strip():
            raise ToolError("text vide")
        block = text if text.endswith("\n") else text + "\n"
        if after_line and not lines[after_line - 1].endswith("\n"):
            block = "\n" + block
        data = ("".join(lines[:after_line]) + block + "".join(lines[after_line:])).encode("utf-8")
        if len(data) > MAX_WRITE_BYTES:
            raise ToolError(f"fichier résultant trop volumineux ({len(data)} o)")
        n = block.strip("\n").count("\n") + 1
        summary = f"insérer {n} ligne(s) dans {rel} après la ligne {after_line}"
        return Proposal("insert_lines", "edit", rel, real, before, data, unified_diff(rel, before, data), summary)

    def replace_lines(self, path: str, start_line: int, end_line: int, text: str) -> Proposal:
        """Remplace les lignes start_line..end_line (incluses, numéros de read_file) par `text` (vide = suppression)."""
        real, rel = self._target(path)
        if not real.is_file():
            raise ToolError(f"fichier introuvable : {rel}{suggest_paths(self.ws, rel)}")
        before = real.read_bytes()
        lines = before.decode("utf-8").splitlines(keepends=True)
        if not 1 <= start_line <= end_line <= len(lines):
            raise ToolError(f"lignes invalides : il faut 1 ≤ start_line ≤ end_line ≤ {len(lines)}")
        block = "" if not text else (text if text.endswith("\n") else text + "\n")
        data = ("".join(lines[: start_line - 1]) + block + "".join(lines[end_line:])).encode("utf-8")
        if data == before:
            raise ToolError("aucun changement : le texte fourni est identique aux lignes remplacées")
        if len(data) > MAX_WRITE_BYTES:
            raise ToolError(f"fichier résultant trop volumineux ({len(data)} o)")
        summary = f"remplacer les lignes {start_line}-{end_line} de {rel}" + (" (suppression)" if not block else "")
        return Proposal("replace_lines", "edit", rel, real, before, data, unified_diff(rel, before, data), summary)

    # ------------------------------------------------------------------ application

    def apply(self, p: Proposal) -> list[Change]:
        """Applique une proposition VALIDÉE. Refuse si la cible a changé depuis la proposition."""
        current = p.real.read_bytes() if p.real.is_file() else None
        if p.op != "mkdir" and (sha256_bytes(current) if current is not None else None) != p.before_sha:
            raise ToolError(f"{p.rel} a changé depuis la proposition : rien n'a été écrit, relis le fichier")
        changes: list[Change] = []
        for d in p.new_dirs:
            if not d.exists():
                d.mkdir()
                changes.append(self.store.record("mkdir", d, None, None, None))
        if p.op != "mkdir":
            assert p.after is not None
            mode = p.real.stat().st_mode & 0o777 if p.real.exists() else None
            atomic_write(p.real, p.after, mode)
            if file_sha(p.real) != sha256_bytes(p.after):
                raise ToolError(f"vérification après écriture échouée pour {p.rel}")
            changes.append(self.store.record(p.op, p.real, p.before, mode, p.after, tool=p.tool))
        self.applied.extend(changes)
        return changes

    # ------------------------------------------------------------------ schémas

    def tools(self) -> dict[str, Tool]:
        specs = [
            Tool("create_directory", "Propose de créer un dossier (avec ses parents) dans le workspace. Soumis à validation.",
                 {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
                 self.create_directory, read_only=False),
            Tool("create_file", "Propose de créer un fichier texte (dossiers parents créés si besoin). Échoue si le fichier "
                 "existe, sauf overwrite=true. Soumis à validation avec diff.",
                 {"type": "object", "properties": {
                     "path": {"type": "string"}, "content": {"type": "string", "description": "Contenu complet du fichier", "maxLength": MAX_WRITE_BYTES},
                     "overwrite": {"type": "boolean"}}, "required": ["path", "content"]},
                 self.create_file, read_only=False),
            Tool("edit_file", "Propose de remplacer un passage exact et unique d'un fichier existant (old_text → new_text). "
                 "Soumis à validation avec diff.",
                 {"type": "object", "properties": {
                     "path": {"type": "string"},
                     "old_text": {"type": "string", "description": "Passage exact actuel", "maxLength": MAX_WRITE_BYTES},
                     "new_text": {"type": "string", "description": "Texte de remplacement", "maxLength": MAX_WRITE_BYTES},
                     "replace_all": {"type": "boolean"}}, "required": ["path", "old_text", "new_text"]},
                 self.edit_file, read_only=False),
            Tool("insert_lines", "Propose d'insérer du texte après une ligne donnée (numéro lu avec read_file ; 0 = début). "
                 "Soumis à validation avec diff.",
                 {"type": "object", "properties": {
                     "path": {"type": "string"}, "after_line": {"type": "integer", "minimum": 0},
                     "text": {"type": "string", "maxLength": MAX_WRITE_BYTES}}, "required": ["path", "after_line", "text"]},
                 self.insert_lines, read_only=False),
            Tool("replace_lines", "Propose de remplacer les lignes start_line à end_line (incluses, numéros lus avec "
                 "read_file) par text — idéal pour réécrire une fonction ou un bloc. Soumis à validation avec diff.",
                 {"type": "object", "properties": {
                     "path": {"type": "string"}, "start_line": {"type": "integer", "minimum": 1},
                     "end_line": {"type": "integer", "minimum": 1},
                     "text": {"type": "string", "maxLength": MAX_WRITE_BYTES}},
                  "required": ["path", "start_line", "end_line", "text"]},
                 self.replace_lines, read_only=False),
        ]
        return {t.name: t for t in specs}


def describe_proposal(p: Proposal) -> str:
    """Texte affiché à l'utilisateur avant validation."""
    head = f"Proposition : {p.summary}"
    if p.new_dirs and p.op != "mkdir":
        head += "\nDossiers créés : " + ", ".join(d.name + "/" for d in p.new_dirs)
    if p.op == "overwrite":
        head += "\n⚠ REMPLACEMENT COMPLET d'un fichier existant"
    for n in p.notes:
        head += f"\nNote : {n}"
    return f"{head}\n{p.diff}"


def proposal_meta(p: Proposal) -> dict[str, Any]:
    return {"op": p.op, "path": p.rel, "before_sha": p.before_sha,
            "after_sha": sha256_bytes(p.after) if p.after is not None else None,
            "diff_lines": p.diff.count("\n"), "new_dirs": [os.path.basename(d) for d in p.new_dirs]}
