"""Qwen Coder Evolved configuration.

Priority order: environment variables > `.env` file > default values.
No external dependency: the `.env` parser is deliberately minimal.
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
BACKENDS = ("lmstudio", "llama-server")


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def load_dotenv(path: Path) -> dict[str, str]:
    """Reads a simple `.env` file (KEY=VALUE, `#` comments). Does not modify os.environ."""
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
    """Expected identity of the original abliterated model (see config/model.lock.json)."""

    api_model_id: str
    publisher: str
    quantization: str
    gguf_path: str = ""   # checked when the server reports the file it loaded (llama-server)
    size_bytes: int = 0

    @classmethod
    def load(cls, path: Path = MODEL_LOCK) -> "ModelLock":
        data = json.loads(path.read_text(encoding="utf-8"))
        quant = str(data.get("quantization", "")).split()[0]  # "Q4_K_S (GGUF v3…)" -> "Q4_K_S"
        return cls(api_model_id=data["api_model_id"], publisher=data["publisher"], quantization=quant,
                   gguf_path=data.get("gguf_path", ""), size_bytes=int(data.get("size_bytes", 0)))

    def matches_file(self, model_path: str) -> bool:
        """True if `model_path` is the locked GGUF itself (same resolved file, same size)."""
        if not self.gguf_path or not model_path:
            return False
        want = Path(self.gguf_path).expanduser().resolve()
        got = Path(model_path).expanduser().resolve()
        return got == want and got.is_file() and got.stat().st_size == self.size_bytes


@dataclass(frozen=True)
class Settings:
    base_url: str = "http://127.0.0.1:1234"
    # "lmstudio" (default) or "llama-server": the latter serves the locked GGUF untouched, optionally with a
    # separate LoRA adapter (--lora), and reports the loaded file and the active adapters.
    backend: str = "lmstudio"
    model: str = "qwen2.5-coder-7b-instruct-abliterated"
    api_token: str = field(default="", repr=False)  # never displayed
    allow_network: bool = False
    log_level: str = "INFO"
    log_dir: Path = ROOT / "logs"
    timeout_s: float = 120.0
    connect_timeout_s: float = 5.0
    max_retries: int = 2
    # Sampling recommended by the model's author (nyan-ame README).
    temperature: float = 0.7
    top_p: float = 0.9
    min_p: float = 0.05
    max_tokens: int = 1024
    # Neutral system prompt by default: no instruction is injected that would
    # reintroduce refusals (directive #1: preserve the abliterated behavior).
    system_prompt: str = ""

    @classmethod
    def load(cls, env_file: Path | None = None) -> "Settings":
        file_vals = load_dotenv(env_file or ROOT / ".env")

        def get(key: str, default: str) -> str:
            return os.environ.get(key, file_vals.get(key, default))

        d = cls()
        backend = get("QCE_BACKEND", d.backend).strip().lower()
        if backend not in BACKENDS:
            raise ValueError(f"QCE_BACKEND={backend!r}: expected one of {', '.join(BACKENDS)}")
        return cls(
            base_url=get("LMSTUDIO_BASE_URL", d.base_url).rstrip("/"),
            backend=backend,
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
