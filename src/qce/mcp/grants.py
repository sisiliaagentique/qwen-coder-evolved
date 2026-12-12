"""Per-tool MCP permissions, decided by the user and pinned to the tool definition.

Modes: off (never exposed to the model), ask (exposed, every call approved by the user), auto (exposed,
called without asking — only for a trusted server, and only if the user sets it).
Default without a decision: ask for a trusted server, off for a third-party server.

Each decision records the tool's fingerprint (SHA-256 of its name, description and input schema).
If the server later changes the tool (a "rug pull"), the decision is suspended (state `changed`, treated
as off) until the user looks at the new definition and allows it again.

Stored in data/mcp/grants.json (outside any workspace, ignored by Git); every change is audited.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from pathlib import Path
from typing import Any

from .config import ROOT

MODES = ("off", "ask", "auto")
DEFAULT_PATH = ROOT / "data" / "mcp" / "grants.json"


def tool_fingerprint(tool: dict[str, Any]) -> str:
    material = {"name": tool.get("name"), "description": tool.get("description") or "",
                "inputSchema": tool.get("inputSchema") or {}}
    return hashlib.sha256(json.dumps(material, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class GrantError(ValueError):
    pass


class GrantStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or Path(os.environ.get("QCE_MCP_GRANTS") or DEFAULT_PATH)
        self.data: dict[str, Any] = {"servers": {}}
        if self.path.exists():
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
            self.data.setdefault("servers", {})

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2, sort_keys=True), encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(self.path)

    def _server(self, server: str) -> dict[str, Any]:
        return self.data["servers"].setdefault(server, {"revoked": False, "tools": {}})

    def server_revoked(self, server: str) -> bool:
        return bool(self.data["servers"].get(server, {}).get("revoked"))

    def state(self, server: str, tool: str, fingerprint: str, trusted: bool) -> str:
        """off | ask | auto | changed (definition differs from the one allowed)."""
        if self.server_revoked(server):
            return "off"
        srv = self.data["servers"].get(server, {})
        rec = srv.get("tools", {}).get(tool)
        if rec is None:
            # After a server-wide revocation, undecided tools stay off even once the server is allowed again.
            return srv.get("default") or ("ask" if trusted else "off")
        if rec["mode"] == "off":
            return "off"
        if rec.get("fingerprint") != fingerprint:
            return "changed"
        if rec["mode"] == "auto" and not trusted:
            return "ask"  # the server lost its trusted status: back to approval
        return rec["mode"]

    def decided(self, server: str, tool: str) -> dict[str, Any] | None:
        return self.data["servers"].get(server, {}).get("tools", {}).get(tool)

    def allow(self, server: str, tool: str, fingerprint: str, mode: str, trusted: bool) -> None:
        if mode not in ("ask", "auto"):
            raise GrantError("mode must be ask or auto")
        if mode == "auto" and not trusted:
            raise GrantError("auto mode is only possible for a trusted server")
        srv = self._server(server)
        srv["revoked"] = False
        srv["tools"][tool] = {"mode": mode, "fingerprint": fingerprint,
                              "at": dt.datetime.now().astimezone().isoformat(timespec="seconds")}
        self._save()

    def revoke(self, server: str, tool: str | None = None) -> None:
        srv = self._server(server)
        now = dt.datetime.now().astimezone().isoformat(timespec="seconds")
        if tool is None:
            srv["revoked"] = True
            srv["default"] = "off"
            srv["revoked_at"] = now
        else:
            prev = srv["tools"].get(tool, {})
            srv["tools"][tool] = {"mode": "off", "fingerprint": prev.get("fingerprint", ""), "at": now}
        self._save()
