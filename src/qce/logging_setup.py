"""Journalisation : fichier rotatif `logs/qce.log` (métadonnées seulement) + stderr."""
from __future__ import annotations

import logging
import logging.handlers
import re
from pathlib import Path

_SECRET_RE = re.compile(r"(Bearer\s+|api[_-]?(?:key|token)\s*[=:]\s*)\S+", re.IGNORECASE)


class RedactFilter(logging.Filter):
    """Filet de sécurité : masque tout jeton qui finirait par erreur dans un message de log."""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        redacted = _SECRET_RE.sub(r"\1***", msg)
        if redacted != msg:
            record.msg, record.args = redacted, None
        return True


def setup_logging(log_dir: Path, level: str = "INFO", verbose: bool = False) -> None:
    root = logging.getLogger("qce")
    if root.handlers:
        return
    root.setLevel(logging.DEBUG)
    redact = RedactFilter()

    log_dir.mkdir(parents=True, exist_ok=True)
    fh = logging.handlers.RotatingFileHandler(log_dir / "qce.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    fh.setLevel(getattr(logging, level, logging.INFO))
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    fh.addFilter(redact)
    root.addHandler(fh)

    sh = logging.StreamHandler()
    sh.setLevel(logging.DEBUG if verbose else logging.WARNING)
    sh.setFormatter(logging.Formatter("[%(levelname)s] %(message)s"))
    sh.addFilter(redact)
    root.addHandler(sh)
