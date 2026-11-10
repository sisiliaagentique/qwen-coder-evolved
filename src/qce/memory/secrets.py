"""Détection de secrets avant mémorisation (étape 7).

Conservatrice : mieux vaut refuser un souvenir légitime ressemblant à un secret que mémoriser un secret.
Renvoie le NOM des motifs détectés, jamais la valeur.
"""
from __future__ import annotations

import math
import re
from collections import Counter

PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("clé privée", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("clé AWS", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("jeton GitHub", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b|\bgithub_pat_[A-Za-z0-9_]{40,}\b")),
    ("jeton GitLab", re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}\b")),
    ("clé OpenAI/Anthropic", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}\b")),
    ("clé Stripe", re.compile(r"\b[sr]k_(?:live|test)_[A-Za-z0-9]{16,}\b")),
    ("jeton Slack", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}\b")),
    ("clé Google", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    ("URL avec identifiants", re.compile(r"[a-z][a-z0-9+.-]*://[^\s/:@]+:[^\s/@]+@", re.IGNORECASE)),
    ("affectation de secret", re.compile(
        r"(?i)\b(?:pass(?:word|wd|phrase)?|mot[ _-]?de[ _-]?passe|mdp|secret|api[_-]?key|access[_-]?key|private[_-]?key|"
        r"token|auth|bearer|client[_-]?secret|credentials?)\b\s*[:=]\s*['\"]?[^\s'\"]{6,}")),
    ("en-tête d'autorisation", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{16,}")),
    ("numéro de carte", re.compile(r"\b(?:\d[ -]?){13,19}\b")),
]


def _entropy(s: str) -> float:
    counts = Counter(s)
    return -sum(c / len(s) * math.log2(c / len(s)) for c in counts.values())


def _high_entropy_tokens(text: str) -> bool:
    """Chaîne longue, sans espace, mêlant classes de caractères et très aléatoire (clé générée)."""
    for tok in re.findall(r"[A-Za-z0-9+/_=-]{24,}", text):
        if tok.isdigit() or tok.isalpha():
            continue
        classes = sum(bool(re.search(p, tok)) for p in (r"[a-z]", r"[A-Z]", r"\d"))
        if classes >= 3 and _entropy(tok) >= 4.0:
            return True
    return False


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for d in reversed(digits):
        n = int(d)
        if alt:
            n = n * 2 - 9 if n * 2 > 9 else n * 2
        total += n
        alt = not alt
    return total % 10 == 0


def find_secrets(text: str) -> list[str]:
    hits: list[str] = []
    for name, pat in PATTERNS:
        for m in pat.finditer(text):
            if name == "numéro de carte":
                digits = re.sub(r"\D", "", m.group(0))
                if not (13 <= len(digits) <= 19 and _luhn(digits)):
                    continue
            hits.append(name)
            break
    if _high_entropy_tokens(text):
        hits.append("chaîne aléatoire (clé probable)")
    return sorted(set(hits))
