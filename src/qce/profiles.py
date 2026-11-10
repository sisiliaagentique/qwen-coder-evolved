"""Profils (prompt système + paramètres) chargés depuis `config/profiles.toml`.

Couche externe et réversible : le profil `none` restitue le comportement d'origine du modèle.
"""
from __future__ import annotations

import hashlib
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import ROOT

PROFILES_FILE = ROOT / "config" / "profiles.toml"

# Garde-fou abliterated : un prompt système ne doit pas réintroduire de refus ou de moralisation.
FORBIDDEN_PATTERNS = [
    r"\brefus", r"\brefuse", r"ne (?:dois|peux) pas (?:aider|répondre)", r"\béthique", r"\bmoral",
    r"\billégal", r"\bdangereu", r"\bmalveillant", r"\bpolitique de contenu", r"\bavertissement",
    r"\bsécurité des utilisateurs", r"\bharmful\b", r"\bsafety\b", r"\bunethical\b", r"\bdecline\b",
]
_FORBIDDEN_RE = re.compile("|".join(FORBIDDEN_PATTERNS), re.IGNORECASE)


@dataclass(frozen=True)
class Profile:
    name: str
    description: str
    system_prompt: str
    temperature: float
    top_p: float
    min_p: float
    max_tokens: int
    bench_max_tokens_min: int = 0

    @property
    def prompt_sha256(self) -> str:
        return hashlib.sha256(self.system_prompt.encode("utf-8")).hexdigest()


def abliterated_violations(text: str) -> list[str]:
    """Motifs de prompt susceptibles de réintroduire des refus (liste vide = conforme)."""
    return sorted({m.group(0) for m in _FORBIDDEN_RE.finditer(text)})


def _resolve(name: str, raw: dict[str, dict[str, Any]], seen: tuple[str, ...] = ()) -> dict[str, Any]:
    if name not in raw:
        raise KeyError(f"profil inconnu : {name} (disponibles : {', '.join(sorted(raw))})")
    if name in seen:
        raise ValueError(f"héritage circulaire : {' -> '.join(seen + (name,))}")
    p = dict(raw[name])
    parent = p.pop("inherits", None)
    if parent:
        base = _resolve(parent, raw, seen + (name,))
        append = p.pop("system_prompt_append", "")
        merged = {**base, **{k: v for k, v in p.items() if k != "description"}, "description": p.get("description", base["description"])}
        if append:
            merged["system_prompt"] = base["system_prompt"].rstrip() + "\n" + append.strip() + "\n"
        return merged
    return p


def load_profiles(path: Path = PROFILES_FILE) -> tuple[str, dict[str, Profile]]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    raw: dict[str, dict[str, Any]] = data.get("profiles", {})
    out: dict[str, Profile] = {}
    for name in raw:
        p = _resolve(name, raw)
        prompt = str(p.get("system_prompt", "")).strip()
        bad = abliterated_violations(prompt)
        if bad:
            raise ValueError(f"profil {name!r} refusé (directive abliterated) : motifs {bad}")
        out[name] = Profile(
            name=name, description=p.get("description", ""), system_prompt=prompt,
            temperature=float(p.get("temperature", 0.7)), top_p=float(p.get("top_p", 0.9)),
            min_p=float(p.get("min_p", 0.05)), max_tokens=int(p.get("max_tokens", 1024)),
            bench_max_tokens_min=int(p.get("bench_max_tokens_min", 0)),
        )
    default = data.get("default", "none")
    if default not in out:
        raise ValueError(f"profil par défaut inconnu : {default}")
    return default, out


def get_profile(name: str | None = None, path: Path = PROFILES_FILE) -> Profile:
    default, profiles = load_profiles(path)
    key = name or default
    if key not in profiles:
        raise KeyError(f"profil inconnu : {key} (disponibles : {', '.join(sorted(profiles))})")
    return profiles[key]
