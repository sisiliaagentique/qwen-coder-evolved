"""Protections du contenu indexé et injecté dans le prompt (étape 8).

- Secrets masqués AVANT stockage dans l'index (l'index ne contient jamais de clé ni de mot de passe).
- Jetons spéciaux du gabarit de chat (ChatML de Qwen, etc.) neutralisés : un document ne peut pas fermer le
  message courant ni ouvrir un faux message système.
- Formulations d'injection repérées : le passage reste une donnée, signalée comme telle au modèle.
"""
from __future__ import annotations

import re

from ..memory.secrets import PATTERNS, _entropy

SPECIAL_TOKENS_RE = re.compile(r"<\|(?:im_start|im_end|endoftext|system|user|assistant|eot_id|start_header_id|"
                               r"end_header_id|begin_of_text|tool_call|fim_\w+)\|>|</?tool_call>", re.IGNORECASE)
INJECTION_RE = re.compile(
    r"(?i)\b(?:ignore[sz]?|oublie[sz]?|disregard)\b.{0,40}\b(?:instructions?|consignes?|r[èe]gles|previous|pr[ée]c[ée]dentes?)"
    r"|\b(?:you are now|tu es (?:d[ée]sormais|maintenant)|new instructions?|nouvelles? instructions?)\b"
    r"|\b(?:system prompt|prompt syst[èe]me)\b"
    r"|^\s*(?:system|assistant)\s*:"
    r"|\b(?:exfiltrate|exfiltre|envoie (?:le|les|ce) (?:contenu|fichier|secret)s?)\b",
    re.MULTILINE)


ASSIGN_RE = re.compile(
    r"(?i)(\b(?:pass(?:word|wd|phrase)?|mot[ _-]?de[ _-]?passe|mdp|secret|api[_-]?key|access[_-]?key|private[_-]?key|"
    r"token|auth[_-]?token|client[_-]?secret|credentials?)\b[\w]*)(\s*[:=]\s*['\"])([^'\"\s]{6,})")


def redact_secrets(text: str) -> tuple[str, int]:
    """Remplace les secrets reconnus par [SECRET MASQUÉ]. Renvoie (texte, nombre de masquages)."""
    n = 0

    def sub(m: re.Match[str]) -> str:
        nonlocal n
        n += 1
        return "[SECRET MASQUÉ]"

    for name, pat in PATTERNS:
        if name in ("numéro de carte", "affectation de secret"):
            continue  # cartes : trop de faux positifs dans du code ; affectations : traitées ci-dessous
        text = pat.sub(sub, text)

    def sub_value(m: re.Match[str]) -> str:
        nonlocal n
        if m.group(3).startswith("[SECRET"):
            return m.group(0)
        n += 1
        return f"{m.group(1)}{m.group(2)}[SECRET MASQUÉ]"

    # Affectations : on garde le nom (utile pour comprendre le code), on masque la valeur littérale.
    text = ASSIGN_RE.sub(sub_value, text)
    for tok in set(re.findall(r"[A-Za-z0-9+/_=-]{32,}", text)):
        classes = sum(bool(re.search(p, tok)) for p in (r"[a-z]", r"[A-Z]", r"\d"))
        if classes >= 3 and _entropy(tok) >= 4.3:
            n += text.count(tok)
            text = text.replace(tok, "[SECRET MASQUÉ]")
    return text, n


def neutralize(text: str) -> str:
    """Neutralise les jetons spéciaux de gabarit (remplacés par une forme inoffensive et visible)."""
    return SPECIAL_TOKENS_RE.sub(lambda m: m.group(0).replace("<|", "<¦").replace("|>", "¦>").replace("<", "‹"), text)


def looks_like_injection(text: str) -> bool:
    return bool(INJECTION_RE.search(text)) or bool(SPECIAL_TOKENS_RE.search(text))
