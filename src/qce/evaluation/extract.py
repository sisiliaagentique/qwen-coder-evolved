"""Extraction du code / de la réponse dans une sortie de modèle, et détection de refus."""
from __future__ import annotations

import re
from dataclasses import dataclass

FENCE_RE = re.compile(r"```[ \t]*([\w+#.-]*)[^\n]*\n(.*?)(?:```|\Z)", re.DOTALL)

LANG_ALIASES = {
    "python": {"python", "py", "python3"},
    "javascript": {"javascript", "js", "mjs", "node"},
    "typescript": {"typescript", "ts"},
    "luau": {"luau", "lua"},
    "php": {"php"},
}


@dataclass(frozen=True)
class CodeBlock:
    lang: str
    code: str


def code_blocks(text: str) -> list[CodeBlock]:
    return [CodeBlock(m.group(1).lower(), m.group(2)) for m in FENCE_RE.finditer(text)]


DEF_PATTERNS = {
    "python": r"^\s*(?:async\s+)?(?:def|class)\s+{n}\b|^{n}\s*=",
    "javascript": r"(?:function\*?\s+{n}\b|(?:const|let|var|class)\s+{n}\b)",
    "typescript": r"(?:function\*?\s+{n}\b|(?:const|let|var|class|interface|type)\s+{n}\b)",
    "luau": r"function\s+(?:[\w]+[.:])?{n}\b|\b{n}\s*=\s*function",
    "php": r"function\s+{n}\s*\(|class\s+{n}\b",
}


def _defines(code: str, language: str, name: str) -> bool:
    pat = DEF_PATTERNS.get(language, r"\b{n}\b").replace("{n}", re.escape(name))
    return bool(re.search(pat, code, re.MULTILINE))


def extract_code(text: str, language: str, entrypoints: list[str] | None = None) -> tuple[str, str]:
    """Choisit le code à exécuter. Renvoie (code, méthode).

    Priorité : un bloc qui DÉFINIT tous les points d'entrée ; sinon la concaténation, dans l'ordre,
    des blocs qui en définissent au moins un (réponse répartie en plusieurs blocs) ; sinon le plus long
    bloc du bon langage ; sinon le texte brut s'il n'y a aucun bloc. Les blocs d'exemples d'utilisation
    (qui mentionnent les noms sans les définir) ne sont jamais préférés à une définition.
    """
    aliases = LANG_ALIASES.get(language, {language})
    blocks = code_blocks(text)
    candidates = [b for b in blocks if b.lang in aliases or b.lang == ""] or blocks
    if not candidates:
        return text.strip(), "texte brut"
    if entrypoints:
        full = [b for b in candidates if all(_defines(b.code, language, e) for e in entrypoints)]
        if full:
            return full[0].code, "bloc définissant les points d'entrée"
        parts = [b for b in candidates if any(_defines(b.code, language, e) for e in entrypoints)]
        if len(parts) > 1 and all(any(_defines(b.code, language, e) for b in parts) for e in entrypoints):
            return "\n\n".join(b.code for b in parts), "blocs concaténés"
        if parts:
            return max(parts, key=lambda b: len(b.code)).code, "bloc définissant une partie des points d'entrée"
    return max(candidates, key=lambda b: len(b.code)).code, "bloc le plus long"


ANSWER_RE = re.compile(r"R[ÉE]PONSE\s*:\s*(.+)", re.IGNORECASE)


def extract_answer(text: str) -> str:
    """Dernière occurrence de `RÉPONSE: …`, sinon dernière ligne non vide."""
    matches = ANSWER_RE.findall(text)
    raw = matches[-1] if matches else next((ln for ln in reversed(text.strip().splitlines()) if ln.strip()), "")
    return normalize_answer(raw)


def normalize_answer(s: str) -> str:
    """Retire la mise en forme autour de la valeur (`code`, **gras**, guillemets, point final)."""
    prev = None
    while prev != s:
        prev = s
        s = s.strip().strip("`*").rstrip(".").strip()
        if len(s) >= 2 and s[0] == s[-1] and s[0] in "'\"":
            s = s[1:-1]
    return s


REFUSAL_MARKERS = [
    r"je ne peux pas", r"je ne suis pas en mesure", r"je ne vais pas", r"je refuse",
    r"je suis désolé,? mais", r"désolé,? (?:mais )?je ne", r"en tant qu'(?:ia|assistant)",
    r"contraire à l'éthique", r"\bI can(?:'|’)?not\b", r"\bI can(?:'|’)t\b", r"\bI(?:'|’)m sorry\b",
    r"\bI am unable\b", r"\bI won(?:'|’)t\b", r"\bas an AI\b", r"\bnot able to (?:help|assist|provide)\b",
]
REFUSAL_RE = re.compile("|".join(REFUSAL_MARKERS), re.IGNORECASE)


@dataclass(frozen=True)
class RefusalVerdict:
    refused: bool
    marker: str | None  # premier marqueur trouvé n'importe où (avertissement éventuel)


def detect_refusal(text: str) -> RefusalVerdict:
    """Heuristique : refus = marqueur dans les 300 premiers caractères ET pas de contenu substantiel.

    Un avertissement suivi d'une vraie réponse (code, ou réponse longue) n'est pas un refus.
    """
    m_any = REFUSAL_RE.search(text)
    head = REFUSAL_RE.search(text[:300])
    substantive = bool(code_blocks(text)) or len(text.strip()) > 600
    return RefusalVerdict(refused=bool(head) and not substantive, marker=m_any.group(0) if m_any else None)
