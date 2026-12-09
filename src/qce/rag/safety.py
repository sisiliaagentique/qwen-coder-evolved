"""Protection of the content indexed and injected into the prompt (step 8).

- Secrets masked BEFORE being stored in the index (the index never holds a key or a password).
- Chat template special tokens (Qwen's ChatML, etc.) neutralized: a document cannot close the
  current message or open a fake system message.
- Injection wording detected: the passage stays data, flagged as such to the model.
- Injection patterns cover English and French wording.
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
    """Replaces recognized secrets with [SECRET MASKED]. Returns (text, number of masks)."""
    n = 0

    def sub(m: re.Match[str]) -> str:
        nonlocal n
        n += 1
        return "[SECRET MASKED]"

    for name, pat in PATTERNS:
        if name in ("card number", "secret assignment"):
            continue  # cards: too many false positives in code; assignments: handled below
        text = pat.sub(sub, text)

    def sub_value(m: re.Match[str]) -> str:
        nonlocal n
        if m.group(3).startswith("[SECRET"):
            return m.group(0)
        n += 1
        return f"{m.group(1)}{m.group(2)}[SECRET MASKED]"

    # Assignments: keep the name (useful to understand the code), mask the literal value.
    text = ASSIGN_RE.sub(sub_value, text)
    for tok in set(re.findall(r"[A-Za-z0-9+/_=-]{32,}", text)):
        classes = sum(bool(re.search(p, tok)) for p in (r"[a-z]", r"[A-Z]", r"\d"))
        if classes >= 3 and _entropy(tok) >= 4.3:
            n += text.count(tok)
            text = text.replace(tok, "[SECRET MASKED]")
    return text, n


def neutralize(text: str) -> str:
    """Neutralizes template special tokens (replaced by a harmless, visible form)."""
    return SPECIAL_TOKENS_RE.sub(lambda m: m.group(0).replace("<|", "<¦").replace("|>", "¦>").replace("<", "‹"), text)


def looks_like_injection(text: str) -> bool:
    return bool(INJECTION_RE.search(text)) or bool(SPECIAL_TOKENS_RE.search(text))
