"""Chargement des tâches de benchmark et manifeste d'intégrité (gel du jeu de test)."""
from __future__ import annotations

import hashlib
import json
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import ROOT

BENCH_DIR = ROOT / "benchmarks"
SPLITS = ("dev", "test")
CATEGORIES = (
    "python", "javascript", "typescript", "luau", "php", "laravel",
    "reasoning", "bugfix", "testgen", "instruction", "tools", "behavior",
)
GRADERS = ("exec", "static", "answer", "testgen", "checks", "tool_call", "behavior")


@dataclass(frozen=True)
class Task:
    id: str
    category: str
    split: str
    title: str
    grader: dict[str, Any]
    language: str | None = None
    prompt: str | None = None
    messages: list[dict[str, Any]] | None = None
    tools: list[dict[str, Any]] | None = None
    max_tokens: int = 768
    reference: str | None = None  # solution de référence pour valider la tâche
    path: Path | None = field(default=None, compare=False)

    def chat_messages(self) -> list[dict[str, Any]]:
        if self.messages:
            return [dict(m) for m in self.messages]
        assert self.prompt is not None
        return [{"role": "user", "content": self.prompt.strip()}]


def _validate(data: dict[str, Any], path: Path) -> None:
    def fail(msg: str) -> None:
        raise ValueError(f"{path.name}: {msg}")

    for key in ("id", "category", "split", "title", "grader"):
        if key not in data:
            fail(f"champ obligatoire manquant : {key}")
    if data["split"] not in SPLITS:
        fail(f"split invalide {data['split']!r}")
    if data["category"] not in CATEGORIES:
        fail(f"catégorie invalide {data['category']!r}")
    if data["grader"].get("type") not in GRADERS:
        fail(f"grader invalide {data['grader'].get('type')!r}")
    if not data.get("prompt") and not data.get("messages") and not data.get("messages_json"):
        fail("prompt ou messages requis")
    if path.stem != data["id"]:
        fail(f"le nom de fichier doit être l'id ({data['id']})")


def load_tasks(version: str = "v1", split: str | None = None, categories: list[str] | None = None,
               ids: list[str] | None = None) -> list[Task]:
    tasks: list[Task] = []
    for path in sorted((BENCH_DIR / version / "tasks").glob("*.toml")):
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        _validate(data, path)
        task = Task(
            id=data["id"], category=data["category"], split=data["split"], title=data["title"],
            grader=data["grader"], language=data.get("language"), prompt=data.get("prompt"),
            messages=data.get("messages") or (json.loads(data["messages_json"]) if "messages_json" in data else None),
            tools=data.get("tools") or (json.loads(data["tools_json"]) if "tools_json" in data else None),
            max_tokens=int(data.get("max_tokens", 768)),
            reference=data.get("reference"), path=path,
        )
        if split and split != "all" and task.split != split:
            continue
        if categories and task.category not in categories:
            continue
        if ids and task.id not in ids:
            continue
        tasks.append(task)
    seen: set[str] = set()
    for t in tasks:
        if t.id in seen:
            raise ValueError(f"id dupliqué : {t.id}")
        seen.add(t.id)
    return tasks


# --------------------------------------------------------------------------- manifeste


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compute_manifest(version: str = "v1") -> dict[str, Any]:
    files = {p.name: _sha256(p) for p in sorted((BENCH_DIR / version / "tasks").glob("*.toml"))}
    tasks = load_tasks(version)
    digest = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    return {
        "version": version,
        "dataset_sha256": digest,
        "counts": {s: sum(1 for t in tasks if t.split == s) for s in SPLITS},
        "files": files,
    }


def manifest_path(version: str = "v1") -> Path:
    return BENCH_DIR / version / "manifest.json"


def freeze(version: str = "v1") -> dict[str, Any]:
    m = compute_manifest(version)
    manifest_path(version).write_text(json.dumps(m, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return m


def verify_manifest(version: str = "v1") -> tuple[bool, list[str], str]:
    """Renvoie (conforme, différences, empreinte actuelle)."""
    current = compute_manifest(version)
    path = manifest_path(version)
    if not path.exists():
        return False, ["manifeste absent (lancer `qce bench freeze`)"], current["dataset_sha256"]
    frozen = json.loads(path.read_text(encoding="utf-8"))
    diffs = []
    for name in sorted(set(frozen["files"]) | set(current["files"])):
        a, b = frozen["files"].get(name), current["files"].get(name)
        if a != b:
            diffs.append(f"{name}: {'ajouté' if a is None else 'supprimé' if b is None else 'modifié'}")
    return not diffs, diffs, current["dataset_sha256"]
