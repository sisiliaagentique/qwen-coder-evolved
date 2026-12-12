"""Configuration of the MCP servers QCE may start (`config/mcp.toml`, or the file in QCE_MCP_CONFIG).

    [servers.demo]
    command = ["python3", "-I", "{root}/examples/mcp/demo_server.py"]
    trust = "trusted"          # trusted | third-party (default: third-party)
    sandbox = true             # default true; false only allowed for a trusted server
    network = false            # default false: the sandbox forbids all network access
    read_paths = ["{root}/examples/mcp"]   # folders under /Users the server may read (its own code…)
    timeout_s = 20             # per tool call
    env = { DEMO_MODE = "1" }  # literal values only: nothing is inherited from your environment

`{root}` is the QCE folder. Nothing here is ever filled from your environment variables, so a server
never receives a key or a token by accident.
"""
from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG = ROOT / "config" / "mcp.toml"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
TRUST = ("trusted", "third-party")
KEYS = {"command", "trust", "sandbox", "network", "read_paths", "timeout_s", "startup_timeout_s", "env",
        "enabled", "description", "max_output_chars"}


class McpConfigError(ValueError):
    pass


@dataclass(frozen=True)
class ServerConfig:
    name: str
    command: tuple[str, ...]
    trust: str = "third-party"
    sandbox: bool = True
    network: bool = False
    read_paths: tuple[str, ...] = ()
    timeout_s: float = 20.0
    startup_timeout_s: float = 15.0
    env: dict[str, str] = field(default_factory=dict)
    enabled: bool = True
    description: str = ""
    max_output_chars: int = 3_000

    @property
    def trusted(self) -> bool:
        return self.trust == "trusted"

    def summary(self) -> str:
        iso = "sandbox" + ("" if not self.network else " + NETWORK") if self.sandbox else "NO SANDBOX"
        return f"{self.name} [{self.trust}, {iso}, timeout {self.timeout_s:g} s]{'' if self.enabled else ' (disabled)'}"


def _expand(s: str) -> str:
    return s.replace("{root}", str(ROOT))


def parse_server(name: str, raw: dict) -> ServerConfig:
    if not NAME_RE.match(name):
        raise McpConfigError(f"invalid server name {name!r} (a-z, 0-9, _ and -, 32 characters max)")
    unknown = set(raw) - KEYS
    if unknown:
        raise McpConfigError(f"{name}: unknown key(s) {', '.join(sorted(unknown))}")
    cmd = raw.get("command")
    if not isinstance(cmd, list) or not cmd or not all(isinstance(c, str) and c for c in cmd):
        raise McpConfigError(f"{name}: command must be a non-empty list of strings (no shell)")
    trust = raw.get("trust", "third-party")
    if trust not in TRUST:
        raise McpConfigError(f"{name}: trust must be one of {', '.join(TRUST)}")
    sandbox = bool(raw.get("sandbox", True))
    if not sandbox and trust != "trusted":
        raise McpConfigError(f"{name}: a third-party server always runs in the sandbox")
    env = raw.get("env", {})
    if not isinstance(env, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in env.items()):
        raise McpConfigError(f"{name}: env must map names to literal strings")
    if any("$" in v for v in env.values()):
        raise McpConfigError(f"{name}: env values are literal; nothing is taken from your environment")
    read_paths = raw.get("read_paths", [])
    if not isinstance(read_paths, list) or not all(isinstance(p, str) for p in read_paths):
        raise McpConfigError(f"{name}: read_paths must be a list of folders")
    timeout = float(raw.get("timeout_s", 20))
    if not 0.1 <= timeout <= 600:
        raise McpConfigError(f"{name}: timeout_s must be between 0.1 and 600")
    return ServerConfig(
        name=name, command=tuple(_expand(c) for c in cmd), trust=trust, sandbox=sandbox,
        network=bool(raw.get("network", False)),
        read_paths=tuple(os.path.realpath(_expand(os.path.expanduser(p))) for p in read_paths),
        timeout_s=timeout, startup_timeout_s=float(raw.get("startup_timeout_s", 15)), env=dict(env),
        enabled=bool(raw.get("enabled", True)), description=str(raw.get("description", "")),
        max_output_chars=int(raw.get("max_output_chars", 3_000)))


def load_servers(path: Path | None = None) -> dict[str, ServerConfig]:
    path = path or Path(os.environ.get("QCE_MCP_CONFIG") or DEFAULT_CONFIG)
    if not path.exists():
        return {}
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    servers = data.get("servers", {})
    if not isinstance(servers, dict):
        raise McpConfigError("[servers] must be a table")
    return {name: parse_server(name, raw) for name, raw in servers.items()}
