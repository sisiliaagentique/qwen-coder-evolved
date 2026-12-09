"""Secret detection before remembering (step 7).

Conservative: better to refuse a legitimate memory item that looks like a secret than to remember a secret.
Returns the NAME of the detected patterns, never the value.
"""
from __future__ import annotations

import math
import re
from collections import Counter

PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("AWS key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b|\bgithub_pat_[A-Za-z0-9_]{40,}\b")),
    ("GitLab token", re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}\b")),
    ("OpenAI/Anthropic key", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}\b")),
    ("Stripe key", re.compile(r"\b[sr]k_(?:live|test)_[A-Za-z0-9]{16,}\b")),
    ("Slack token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}\b")),
    ("Google key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    ("URL with credentials", re.compile(r"[a-z][a-z0-9+.-]*://[^\s/:@]+:[^\s/@]+@", re.IGNORECASE)),
    ("secret assignment", re.compile(
        # No \b around the keyword: "_" is a word character, so `db_password = …` or `API_TOKEN=…` would slip through.
        r"(?i)(?<![a-z0-9])(?:pass(?:word|wd|phrase)?|mot[ _-]?de[ _-]?passe|mdp|secret|api[_-]?key|access[_-]?key|"
        r"private[_-]?key|token|auth|bearer|client[_-]?secret|credentials?)(?![a-z0-9])\s*[:=]\s*['\"]?[^\s'\"]{6,}")),
    ("authorization header", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{16,}")),
    ("card number", re.compile(r"\b(?:\d[ -]?){13,19}\b")),
]


def _entropy(s: str) -> float:
    counts = Counter(s)
    return -sum(c / len(s) * math.log2(c / len(s)) for c in counts.values())


def _high_entropy_tokens(text: str) -> bool:
    """Long string, no spaces, mixing character classes and highly random (generated key)."""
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
            if name == "card number":
                digits = re.sub(r"\D", "", m.group(0))
                if not (13 <= len(digits) <= 19 and _luhn(digits)):
                    continue
            hits.append(name)
            break
    if _high_entropy_tokens(text):
        hits.append("random string (probable key)")
    return sorted(set(hits))
