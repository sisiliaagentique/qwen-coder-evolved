"""Journal d'audit de l'agent (JSON Lines) : actions et décisions, jamais le contenu des fichiers.

La question et la réponse ne sont pas recopiées : seules leur longueur et leur empreinte SHA-256 le sont.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import uuid
from pathlib import Path
from typing import Any


def fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


class AuditLog:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.session = uuid.uuid4().hex[:12]
        path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, event: str, **fields: Any) -> None:
        rec = {"ts": dt.datetime.now().astimezone().isoformat(timespec="milliseconds"),
               "session": self.session, "event": event, **fields}
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
