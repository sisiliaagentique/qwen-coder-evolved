"""Outils en lecture seule : lister, lire, rechercher, inspecter Git.

Aucun de ces outils n'écrit. Git est appelé avec une liste FERMÉE d'actions, des options qui
neutralisent tout ce qu'un dépôt pourrait exécuter (hooks, fsmonitor, pager, diff externe, textconv),
sans configuration globale, et sous `sandbox-exec` interdisant toute écriture et le réseau.
"""
from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..permissions import SKIP_DIRS, AccessDenied, Workspace


class ToolError(Exception):
    """Erreur d'exécution ou d'arguments, renvoyée au modèle comme résultat d'outil."""


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    func: Callable[..., str]
    read_only: bool = True

    def schema(self) -> dict[str, Any]:
        return {"type": "function", "function": {"name": self.name, "description": self.description, "parameters": self.parameters}}


# --------------------------------------------------------------------------- validation des arguments


def validate_args(tool: Tool, args: Any) -> dict[str, Any]:
    """Validation stricte (sous-ensemble de JSON Schema) avec coercition sûre des entiers/booléens en texte."""
    if not isinstance(args, dict):
        raise ToolError("les arguments doivent être un objet JSON")
    props: dict[str, Any] = tool.parameters.get("properties", {})
    unknown = sorted(set(args) - set(props))
    if unknown:
        raise ToolError(f"argument(s) inconnu(s) : {', '.join(unknown)} (attendus : {', '.join(props)})")
    for req in tool.parameters.get("required", []):
        if req not in args:
            raise ToolError(f"argument obligatoire manquant : {req}")
    out: dict[str, Any] = {}
    for key, val in args.items():
        spec = props[key]
        typ = spec.get("type")
        if typ == "integer":
            if isinstance(val, str) and re.fullmatch(r"-?\d+", val.strip()):
                val = int(val)
            if not isinstance(val, int) or isinstance(val, bool):
                raise ToolError(f"{key} doit être un entier")
            if "minimum" in spec and val < spec["minimum"]:
                raise ToolError(f"{key} doit être ≥ {spec['minimum']}")
            if "maximum" in spec and val > spec["maximum"]:
                val = spec["maximum"]  # plafonné plutôt que refusé
        elif typ == "boolean":
            if isinstance(val, str) and val.lower() in {"true", "false"}:
                val = val.lower() == "true"
            if not isinstance(val, bool):
                raise ToolError(f"{key} doit être un booléen")
        elif typ == "string":
            if not isinstance(val, str):
                raise ToolError(f"{key} doit être une chaîne")
            max_len = int(spec.get("maxLength", 500))  # 500 par défaut (chemins, requêtes) ; contenu : voir schéma
            if len(val) > max_len:
                raise ToolError(f"{key} trop long ({len(val)} caractères, {max_len} max)")
        if "enum" in spec and val not in spec["enum"]:
            raise ToolError(f"{key} doit valoir l'une de : {', '.join(map(str, spec['enum']))}")
        out[key] = val
    return out


# --------------------------------------------------------------------------- utilitaires


def _is_binary(path: Path) -> bool:
    with path.open("rb") as f:
        return b"\0" in f.read(8192)


def _clip(line: str, n: int) -> str:
    line = line.rstrip("\n")
    return line if len(line) <= n else line[:n] + " …"


def _walk(ws: Workspace, start: Path) -> Any:
    """Parcours sans suivre les liens symboliques, en sautant les dossiers lourds ou sensibles."""
    for dirpath, dirnames, filenames in os.walk(start, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not ws.is_sensitive(Path(dirpath, d)))
        for name in sorted(filenames):
            yield Path(dirpath, name)


def suggest_paths(ws: Workspace, path: str, limit: int = 5) -> str:
    """Suggestions « vouliez-vous dire » : fichiers du même nom ailleurs dans le workspace."""
    name = Path(path).name
    if not name:
        return ""
    found: list[str] = []
    for i, f in enumerate(_walk(ws, ws.root)):
        if i > ws.limits.max_search_files:
            break
        if f.name == name and not f.is_symlink() and not ws.is_sensitive(f):
            found.append(ws.rel(f))
            if len(found) >= limit:
                break
    return f" — fichier(s) portant ce nom dans le workspace : {', '.join(found)}" if found else ""


# --------------------------------------------------------------------------- outils


def make_tools(ws: Workspace) -> dict[str, Tool]:
    lim = ws.limits

    def list_directory(path: str = ".", depth: int = 1) -> str:
        root = ws.resolve(path)
        if not root.is_dir():
            raise ToolError(f"pas un dossier : {path}")
        lines: list[str] = []
        truncated = False

        def visit(d: Path, level: int) -> None:
            nonlocal truncated
            try:
                entries = sorted(d.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
            except PermissionError:
                lines.append("  " * level + "[accès refusé par le système]")
                return
            for p in entries:
                if len(lines) >= lim.max_list_entries:
                    truncated = True
                    return
                indent = "  " * level
                if p.is_symlink():
                    target = os.path.realpath(p)
                    inside = Path(target) == ws.root or ws.root in Path(target).parents
                    lines.append(f"{indent}{p.name} -> lien {'interne' if inside else 'externe (non suivi)'}")
                elif p.is_dir():
                    skipped = p.name in SKIP_DIRS or ws.is_sensitive(p)
                    lines.append(f"{indent}{p.name}/" + (" (non parcouru)" if skipped else ""))
                    if not skipped and level + 1 < depth:
                        visit(p, level + 1)
                else:
                    tag = " (sensible, illisible)" if ws.is_sensitive(p) and not ws.allow_sensitive else ""
                    lines.append(f"{indent}{p.name}  [{p.stat().st_size} o]{tag}")

        visit(root, 0)
        head = f"{ws.rel(root)}/ (profondeur {depth})"
        return "\n".join([head, *lines] + (["… liste tronquée"] if truncated else [])) if lines else f"{head}\n(vide)"

    def read_file(path: str, start_line: int = 1, max_lines: int = lim.max_read_lines) -> str:
        p = ws.resolve(path)
        if p.is_dir():
            raise ToolError(f"{path} est un dossier : utilise list_directory")
        if not p.is_file():
            raise ToolError(f"fichier introuvable : {path}{suggest_paths(ws, path)}")
        size = p.stat().st_size
        if size > lim.max_search_file_bytes:
            raise ToolError(f"fichier trop volumineux ({size} o > {lim.max_search_file_bytes} o)")
        if _is_binary(p):
            raise ToolError(f"fichier binaire non lisible : {path}")
        text = p.read_text(encoding="utf-8", errors="replace").splitlines()
        total = len(text)
        start = max(1, start_line)
        end = min(total, start + max(1, min(max_lines, lim.max_read_lines)) - 1)
        if start > total and total > 0:
            raise ToolError(f"start_line {start} au-delà de la fin ({total} lignes)")
        # Coupe à une frontière de ligne pour rester dans le budget de sortie, et indique où reprendre.
        budget = lim.max_tool_output_chars - 200
        body: list[str] = []
        used = 0
        last = start - 1
        for i in range(start, end + 1):
            line = f"{i:>5}| {_clip(text[i - 1], lim.max_line_chars)}"
            if body and used + len(line) + 1 > budget:
                break
            body.append(line)
            used += len(line) + 1
            last = i
        more = f" — SUITE NON LUE : appelle read_file avec start_line={last + 1}" if last < total else ""
        return f"{ws.rel(p)} (lignes {start}-{last} sur {total}{more})\n" + "\n".join(body)

    def search_text(query: str, path: str = ".", regex: bool = False, case_sensitive: bool = False) -> str:
        root = ws.resolve(path)
        if not query:
            raise ToolError("query vide")
        flags = 0 if case_sensitive else re.IGNORECASE
        try:
            pat = re.compile(query if regex else re.escape(query), flags)
        except re.error as e:
            raise ToolError(f"expression régulière invalide : {e}") from None
        files = [root] if root.is_file() else _walk(ws, root)
        results: list[str] = []
        scanned = 0
        for f in files:
            if f.is_symlink() or ws.is_sensitive(f):
                continue
            scanned += 1
            if scanned > lim.max_search_files:
                results.append(f"… arrêt : plus de {lim.max_search_files} fichiers parcourus")
                break
            try:
                if f.stat().st_size > lim.max_search_file_bytes or _is_binary(f):
                    continue
                with f.open(encoding="utf-8", errors="replace") as fh:
                    for n, line in enumerate(fh, 1):
                        if pat.search(line):
                            results.append(f"{ws.rel(f)}:{n}: {_clip(line.strip(), 200)}")
                            if len(results) >= lim.max_search_results:
                                return "\n".join(results + [f"… {lim.max_search_results} résultats max atteints"])
            except OSError:
                continue
        return "\n".join(results) if results else f"aucun résultat pour {query!r} ({scanned} fichiers parcourus)"

    def git_inspect(action: str, max_count: int = 10) -> str:
        return run_git(ws, action, max_count)

    tools = [
        Tool("list_directory", "Liste le contenu d'un dossier du workspace (fichiers avec taille, sous-dossiers).",
             {"type": "object", "properties": {
                 "path": {"type": "string", "description": "Chemin relatif au workspace (défaut « . »)"},
                 "depth": {"type": "integer", "minimum": 1, "maximum": lim.max_list_depth, "description": "Profondeur (1 à 3)"}},
              "required": []}, list_directory),
        Tool("read_file", "Lit un fichier texte du workspace, avec numéros de ligne, par fenêtre de lignes.",
             {"type": "object", "properties": {
                 "path": {"type": "string", "description": "Chemin relatif du fichier"},
                 "start_line": {"type": "integer", "minimum": 1, "description": "Première ligne (défaut 1)"},
                 "max_lines": {"type": "integer", "minimum": 1, "maximum": lim.max_read_lines}},
              "required": ["path"]}, read_file),
        Tool("search_text", "Recherche un texte (ou une regex) dans les fichiers du workspace ; renvoie chemin:ligne: extrait.",
             {"type": "object", "properties": {
                 "query": {"type": "string", "description": "Texte ou expression régulière à chercher"},
                 "path": {"type": "string", "description": "Dossier ou fichier où chercher (défaut « . »)"},
                 "regex": {"type": "boolean"}, "case_sensitive": {"type": "boolean"}},
              "required": ["query"]}, search_text),
        Tool("git_inspect", "Inspecte le dépôt Git du workspace en lecture seule : status, log, branches ou diff_stat.",
             {"type": "object", "properties": {
                 "action": {"type": "string", "enum": ["status", "log", "branches", "diff_stat"]},
                 "max_count": {"type": "integer", "minimum": 1, "maximum": 30, "description": "Nombre de commits pour log"}},
              "required": ["action"]}, git_inspect),
    ]
    return {t.name: t for t in tools}


# --------------------------------------------------------------------------- Git en lecture seule

GIT_SAFE = [
    "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-c", "core.pager=cat",
    "-c", "diff.external=", "-c", "color.ui=false", "-c", "core.untrackedCache=false", "--no-pager",
]
GIT_ACTIONS: dict[str, list[str]] = {
    "status": ["--no-optional-locks", "status", "--short", "--branch"],
    "log": ["log", "--no-color", "--date=short", "--format=%h %ad %s", "-n", "{n}"],  # sans noms ni e-mails
    "branches": ["branch", "--list", "--format=%(HEAD) %(refname:short) %(objectname:short) %(subject)"],
    "diff_stat": ["--no-optional-locks", "diff", "--stat", "--no-ext-diff", "--no-textconv", "HEAD"],
}
GIT_READONLY_PROFILE = """(version 1)
(allow default)
(deny network*)
(deny file-write*)
(allow file-write* (literal "/dev/null"))
"""


def run_git(ws: Workspace, action: str, max_count: int = 10) -> str:
    if action not in GIT_ACTIONS:
        raise ToolError(f"action Git non autorisée : {action}")
    git = shutil.which("git")
    if not git:
        raise ToolError("git introuvable")
    if not (ws.root / ".git").exists():
        raise ToolError("le workspace n'est pas la racine d'un dépôt Git")
    args = [a.replace("{n}", str(max_count)) for a in GIT_ACTIONS[action]]
    argv = [git, *GIT_SAFE, "-C", str(ws.root), *args]
    with tempfile.TemporaryDirectory(prefix="qce-git-") as home:
        env = {"PATH": "/usr/bin:/bin:/opt/homebrew/bin", "HOME": home, "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0",
               "LANG": "C", "GIT_PAGER": "cat", "PAGER": "cat"}
        prof = None
        if platform.system() == "Darwin" and Path("/usr/bin/sandbox-exec").exists():
            prof = Path(home) / "ro.sb"
            prof.write_text(GIT_READONLY_PROFILE)  # écrit avant le lancement du bac à sable
            argv = ["/usr/bin/sandbox-exec", "-f", str(prof), *argv]
        try:
            r = subprocess.run(argv, capture_output=True, text=True, timeout=ws.limits.git_timeout_s,
                               env=env, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise ToolError("git : délai dépassé") from None
    if r.returncode != 0:
        raise ToolError(f"git {action} a échoué : {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout.strip() or f"(git {action} : aucune sortie)"


def describe_error(e: Exception) -> str:
    if isinstance(e, (AccessDenied, ToolError)):
        return f"ERREUR : {e}"
    return f"ERREUR interne ({type(e).__name__}) : {e}"
