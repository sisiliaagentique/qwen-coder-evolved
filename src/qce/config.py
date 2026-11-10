"""Configuration de Qwen Coder Evolved.

Ordre de priorité : variables d'environnement > fichier `.env` > valeurs par défaut.
Aucune dépendance externe : le parseur `.env` est volontairement minimal.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2]
MODEL_LOCK = ROOT / "config" / "model.lock.json"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def load_dotenv(path: Path) -> dict[str, str]:
    """Lit un fichier `.env` simple (KEY=VALUE, commentaires `#`). Ne modifie pas os.environ."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "'\"":
            val = val[1:-1]
        values[key.strip()] = val
    return values


@dataclass(frozen=True)
class ModelLock:
    """Identité attendue du modèle abliterated original (voir config/model.lock.json)."""

    api_model_id: str
    publisher: str
    quantization: str

    @classmethod
    def load(cls, path: Path = MODEL_LOCK) -> "ModelLock":
        data = json.loads(path.read_text(encoding="utf-8"))
        quant = str(data.get("quantization", "")).split()[0]  # "Q4_K_S (GGUF v3…)" -> "Q4_K_S"
        return cls(api_model_id=data["api_model_id"], publisher=data["publisher"], quantization=quant)


@dataclass(frozen=True)
class Settings:
    base_url: str = "http://127.0.0.1:1234"
    model: str = "qwen2.5-coder-7b-instruct-abliterated"
    api_token: str = field(default="", repr=False)  # jamais affiché
    allow_network: bool = False
    log_level: str = "INFO"
    log_dir: Path = ROOT / "logs"
    timeout_s: float = 120.0
    connect_timeout_s: float = 5.0
    max_retries: int = 2
    # Échantillonnage recommandé par l'auteur du modèle (README nyan-ame).
    temperature: float = 0.7
    top_p: float = 0.9
    min_p: float = 0.05
    max_tokens: int = 1024
    # Prompt système neutre par défaut : on n'injecte aucune consigne qui
    # réintroduirait des refus (directive n°1 : préserver l'aspect abliterated).
    system_prompt: str = ""

    @classmethod
    def load(cls, env_file: Path | None = None) -> "Settings":
        file_vals = load_dotenv(env_file or ROOT / ".env")

        def get(key: str, default: str) -> str:
            return os.environ.get(key, file_vals.get(key, default))

        d = cls()
        return cls(
            base_url=get("LMSTUDIO_BASE_URL", d.base_url).rstrip("/"),
            model=get("LMSTUDIO_MODEL", d.model),
            api_token=get("LMSTUDIO_API_TOKEN", ""),
            allow_network=_truthy(get("QCE_ALLOW_NETWORK", "false")),
            log_level=get("QCE_LOG_LEVEL", d.log_level).upper(),
            log_dir=Path(get("QCE_LOG_DIR", str(d.log_dir))),
            timeout_s=float(get("QCE_TIMEOUT_S", str(d.timeout_s))),
            max_retries=int(get("QCE_MAX_RETRIES", str(d.max_retries))),
            temperature=float(get("QCE_TEMPERATURE", str(d.temperature))),
            top_p=float(get("QCE_TOP_P", str(d.top_p))),
            min_p=float(get("QCE_MIN_P", str(d.min_p))),
            max_tokens=int(get("QCE_MAX_TOKENS", str(d.max_tokens))),
            system_prompt=get("QCE_SYSTEM_PROMPT", d.system_prompt),
        )

    def is_local(self) -> bool:
        return (urlparse(self.base_url).hostname or "") in LOCAL_HOSTS
