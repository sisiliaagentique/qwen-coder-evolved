"""Découpage des fichiers en morceaux adaptés au code, avec numéros de ligne (étape 8).

Principe agnostique du langage : couper aux débuts de définitions de haut niveau (fonction, classe, type,
module, titre Markdown…) reconnus par expression régulière selon l'extension, fusionner les blocs trop petits,
redécouper les blocs trop longs en fenêtres chevauchantes. Chaque morceau garde chemin, lignes, langage et
symbole principal pour les citations `chemin:début-fin`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

MAX_CHARS = 1400      # nomic-embed chargé à 2 048 tokens ; marge pour le préfixe et le code dense
MIN_CHARS = 250
WINDOW_LINES = 40
OVERLAP_LINES = 6

LANGS: dict[str, str] = {
    ".py": "python", ".pyi": "python", ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".jsx": "javascript", ".ts": "typescript", ".tsx": "typescript", ".mts": "typescript", ".rs": "rust",
    ".go": "go", ".c": "c", ".h": "c", ".cc": "cpp", ".cpp": "cpp", ".cxx": "cpp", ".hpp": "cpp", ".hh": "cpp",
    ".java": "java", ".kt": "kotlin", ".swift": "swift", ".rb": "ruby", ".php": "php", ".lua": "lua",
    ".luau": "luau", ".sh": "bash", ".bash": "bash", ".zsh": "bash", ".cs": "csharp", ".scala": "scala",
    ".md": "markdown", ".rst": "rst", ".txt": "text", ".toml": "toml", ".yaml": "yaml", ".yml": "yaml",
    ".json": "json", ".html": "html", ".css": "css", ".sql": "sql", ".mk": "make", ".cmake": "cmake",
}
NAMED = {"Makefile": "make", "Dockerfile": "docker", "CMakeLists.txt": "cmake", "Cargo.toml": "toml"}

# Débuts de définitions de haut niveau (colonne 0, ou après export/pub/async…).
DEF_PATTERNS: dict[str, str] = {
    "python": r"^(?:async\s+def|def|class)\s+(\w+)|^@\w",
    "javascript": r"^(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function\*?\s+(\w+)|class\s+(\w+)|(?:const|let|var)\s+(\w+)\s*=)",
    "typescript": r"^(?:export\s+)?(?:default\s+)?(?:declare\s+)?(?:async\s+)?(?:function\*?\s+(\w+)|class\s+(\w+)|interface\s+(\w+)|type\s+(\w+)|enum\s+(\w+)|(?:const|let)\s+(\w+)\s*=)",
    "rust": r"^(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?(?:fn\s+(\w+)|struct\s+(\w+)|enum\s+(\w+)|trait\s+(\w+)|impl\b[^{]*?(\w+)\s*(?:<[^{]*>)?\s*\{|mod\s+(\w+)|macro_rules!\s*(\w+))",
    "go": r"^(?:func\s+(?:\([^)]*\)\s*)?(\w+)|type\s+(\w+))",
    "c": r"^(?:static\s+|extern\s+|inline\s+)*[A-Za-z_][\w\s\*]*?\b(\w+)\s*\([^;]*$|^(?:typedef\s+)?struct\s+(\w+)|^#define\s+(\w+)",
    "cpp": r"^(?:template\s*<.*>\s*)?(?:class|struct|namespace)\s+(\w+)|^[A-Za-z_][\w:<>\s\*&]*?\b(\w+)\s*\([^;]*$",
    "java": r"^\s{0,4}(?:public|private|protected|static|final|abstract|\s)*(?:class|interface|enum|record)\s+(\w+)|^\s{4}(?:public|private|protected|static|final|\s)+[\w<>\[\], ]+\s+(\w+)\s*\(",
    "csharp": r"^\s{0,4}(?:public|private|internal|protected|static|sealed|abstract|partial|\s)*(?:class|interface|struct|enum|record)\s+(\w+)",
    "ruby": r"^\s{0,2}(?:def|class|module)\s+([\w.:]+)",
    "php": r"^\s{0,4}(?:(?:public|private|protected|static|abstract|final)\s+)*(?:function|class|interface|trait)\s+(\w+)",
    "lua": r"^(?:local\s+)?function\s+([\w.:]+)",
    "luau": r"^(?:local\s+)?function\s+([\w.:]+)|^(?:export\s+)?type\s+(\w+)",
    "bash": r"^(?:function\s+)?(\w+)\s*\(\)\s*\{?",
    "kotlin": r"^(?:\w+\s+)*(?:fun|class|object|interface)\s+(\w+)",
    "swift": r"^(?:\w+\s+)*(?:func|class|struct|enum|protocol|extension)\s+(\w+)",
    "scala": r"^(?:\w+\s+)*(?:def|class|object|trait)\s+(\w+)",
    "markdown": r"^(#{1,4})\s+(.+)",
    "rst": r"^([=\-~^]{3,})\s*$",
}


@dataclass(frozen=True)
class Chunk:
    path: str
    start: int          # 1-indexé, inclus
    end: int            # inclus
    lang: str
    symbol: str
    text: str

    @property
    def cite(self) -> str:
        return f"{self.path}:{self.start}-{self.end}"


def language_of(path: str) -> str | None:
    p = Path(path)
    return NAMED.get(p.name) or LANGS.get(p.suffix.lower())


def _symbol(match: re.Match[str] | None) -> str:
    if not match:
        return ""
    groups = [g for g in match.groups() if g and not set(g) <= set("#=-~^")]
    return groups[0].strip()[:80] if groups else match.group(0).strip()[:80]


def _boundaries(lines: list[str], lang: str) -> list[tuple[int, str]]:
    pat = DEF_PATTERNS.get(lang)
    if not pat:
        return [(0, "")]
    rx = re.compile(pat)
    out: list[tuple[int, str]] = [(0, "")]
    for i, ln in enumerate(lines):
        m = rx.match(ln)
        if not m:
            continue
        # Les décorateurs Python restent attachés à la définition qui suit (et lui empruntent son nom).
        if lang == "python" and i > 0 and lines[i - 1].startswith("@"):
            continue
        sym = _symbol(m)
        if lang == "python" and ln.startswith("@"):
            nxt = next((x for x in lines[i + 1:i + 12] if not x.startswith("@")), "")
            dm = re.match(r"(?:async\s+def|def|class)\s+(\w+)", nxt)
            sym = dm.group(1) if dm else ""
        if i == 0:
            out[0] = (0, sym)
        else:
            out.append((i, sym))
    return out


def _windows(lines: list[str], start: int, end: int) -> list[tuple[int, int]]:
    """Fenêtres chevauchantes [a, b) dans [start, end) respectant MAX_CHARS."""
    spans: list[tuple[int, int]] = []
    a = start
    while a < end:
        b, size = a, 0
        while b < end and (b - a) < WINDOW_LINES and size + len(lines[b]) <= MAX_CHARS:
            size += len(lines[b])
            b += 1
        if b == a:  # ligne unique plus longue que MAX_CHARS
            b = a + 1
        spans.append((a, b))
        if b >= end:
            break
        a = max(b - OVERLAP_LINES, a + 1)
    return spans


def chunk_text(path: str, text: str, lang: str | None = None) -> list[Chunk]:
    lang = lang or language_of(path) or "text"
    lines = text.splitlines(keepends=True)
    if not lines:
        return []
    bounds = _boundaries(lines, lang) + [(len(lines), "")]
    # Blocs bruts entre deux définitions, puis fusion des petits blocs voisins.
    blocks: list[list] = []
    for (a, sym), (b, _) in zip(bounds, bounds[1:]):
        if a >= b:
            continue
        size = sum(len(x) for x in lines[a:b])
        if blocks and (size < MIN_CHARS or blocks[-1][3] < MIN_CHARS) and blocks[-1][3] + size <= MAX_CHARS:
            blocks[-1][1] = b
            blocks[-1][3] += size
            names = [n for n in blocks[-1][2].split(", ") if n]
            if sym and sym not in names and len(names) < 8:
                names.append(sym)
            blocks[-1][2] = ", ".join(names)
        else:
            blocks.append([a, b, sym, size])
    out: list[Chunk] = []
    for a, b, sym, size in blocks:
        spans = [(a, b)] if size <= MAX_CHARS else _windows(lines, a, b)
        for x, y in spans:
            body = "".join(lines[x:y])
            if body.strip():
                out.append(Chunk(path, x + 1, y, lang, sym, body[: MAX_CHARS * 2]))
    return out
