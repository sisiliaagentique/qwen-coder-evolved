"""Minimal MCP client over stdio (JSON-RPC 2.0, one message per line), standard library only.

The server is a separate process, started WITHOUT a shell, with a minimal environment (nothing inherited)
and, by default, under `sandbox-exec`: no network, no reading of /Users except the folders listed in
`read_paths`, no reading of the temporary folders of other programs, writes limited to a scratch folder
that is deleted when the server stops. Only what QCE sends on stdin reaches it.

Requests the server makes to the client (sampling, roots, elicitation) are refused: QCE declares no
client capability, so a server can neither drive the model nor list your folders.
"""
from __future__ import annotations

import json
import os
import queue
import resource
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

from .. import __version__
from ..evaluation.sandbox import SAFE_PATH, sandbox_available
from .config import ServerConfig

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_LINE_BYTES = 4_000_000      # a larger message stops the server
MAX_STDERR_LINES = 200


class McpError(Exception):
    """Protocol, startup or transport error."""


class McpTimeout(McpError):
    pass


def sandbox_profile(scratch: Path, read_paths: tuple[str, ...], network: bool) -> str:
    def q(p: str) -> str:
        return json.dumps(p)  # escapes quotes and backslashes

    allow_read = "".join(f"(allow file-read* (subpath {q(p)}))\n" for p in read_paths)
    # Path resolution needs the metadata (not the content) of the parent folders of each allowed path.
    parents = sorted({str(a) for p in read_paths for a in Path(p).parents if str(a).startswith("/Users")})
    meta = "".join(f"(allow file-read-metadata (literal {q(p)}))\n" for p in parents)
    return (
        "(version 1)\n(allow default)\n"
        + ("" if network else "(deny network*)\n")
        + "(deny file-write*)\n"
        f"(allow file-write* (subpath {q(str(scratch))}) (literal \"/dev/null\") (literal \"/dev/zero\"))\n"
        "(deny file-read* (subpath \"/Users\") (subpath \"/private/tmp\") (subpath \"/private/var/folders\") "
        "(subpath \"/Volumes\"))\n"
        f"(allow file-read* (subpath {q(str(scratch))}))\n"
        + allow_read + meta
    )


def _limits() -> None:
    fsize = 50 * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_FSIZE, (fsize, fsize))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


class McpClient:
    def __init__(self, cfg: ServerConfig) -> None:
        self.cfg = cfg
        self.proc: subprocess.Popen[bytes] | None = None
        self.scratch: Path | None = None
        self.isolated = False
        self.server_info: dict[str, Any] = {}
        self.capabilities: dict[str, Any] = {}
        self.instructions = ""
        self.protocol_version = ""
        self.list_changed = False
        self.requests_sent: list[str] = []     # methods sent (tests: proof that a refused call never left)
        self.stderr_tail: deque[str] = deque(maxlen=MAX_STDERR_LINES)
        self._next_id = 0
        self._pending: dict[int, queue.Queue[dict[str, Any]]] = {}
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._closed = threading.Event()

    # ------------------------------------------------------------------ lifecycle

    def start(self) -> None:
        if self.cfg.sandbox and not sandbox_available():
            raise McpError(f"{self.cfg.name}: sandbox unavailable (sandbox-exec missing): start refused")
        self.scratch = Path(os.path.realpath(tempfile.mkdtemp(prefix=f"qce-mcp-{self.cfg.name}-")))
        argv = list(self.cfg.command)
        if self.cfg.sandbox:
            prof = self.scratch / ".profile.sb"
            prof.write_text(sandbox_profile(self.scratch, self.cfg.read_paths, self.cfg.network))
            argv = ["/usr/bin/sandbox-exec", "-f", str(prof), *argv]
            self.isolated = True
        env = {"PATH": SAFE_PATH, "HOME": str(self.scratch), "TMPDIR": str(self.scratch), "LANG": "en_US.UTF-8",
               "PYTHONDONTWRITEBYTECODE": "1", "NO_COLOR": "1", **self.cfg.env}
        try:
            self.proc = subprocess.Popen(argv, cwd=self.scratch, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, start_new_session=True, preexec_fn=_limits)  # noqa: PLW1509
        except OSError as e:
            self.close()
            raise McpError(f"{self.cfg.name}: cannot start {self.cfg.command[0]!r}: {e}") from e
        self._threads = [threading.Thread(target=self._read_stdout, daemon=True),
                         threading.Thread(target=self._read_stderr, daemon=True)]
        for t in self._threads:
            t.start()
        try:
            res = self.request("initialize", {
                "protocolVersion": PROTOCOL_VERSIONS[0], "capabilities": {},
                "clientInfo": {"name": "qce", "version": __version__}}, timeout=self.cfg.startup_timeout_s)
        except McpError:
            self.close()
            raise
        version = res.get("protocolVersion", "")
        if version not in PROTOCOL_VERSIONS:
            self.close()
            raise McpError(f"{self.cfg.name}: unsupported protocol version {version!r}")
        self.protocol_version = version
        self.server_info = res.get("serverInfo") or {}
        self.capabilities = res.get("capabilities") or {}
        self.instructions = str(res.get("instructions") or "")[:2000]  # shown to the user, never to the model
        if "tools" not in self.capabilities:
            self.close()
            raise McpError(f"{self.cfg.name}: the server does not offer tools")
        self.notify("notifications/initialized")

    def close(self) -> None:
        self._closed.set()
        proc, self.proc = self.proc, None
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.close()
                proc.wait(timeout=2)
            except (subprocess.TimeoutExpired, OSError):
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                proc.wait(timeout=5)
            for t in getattr(self, "_threads", []):
                t.join(timeout=1)  # readers stop at end of file once the process is gone
            for pipe in (proc.stdout, proc.stderr):
                try:
                    if pipe:
                        pipe.close()
                except OSError:
                    pass
        if self.scratch is not None:
            shutil.rmtree(self.scratch, ignore_errors=True)
            self.scratch = None
        with self._lock:
            for q in self._pending.values():
                q.put({"error": {"code": -32000, "message": "server stopped"}})
            self._pending.clear()

    def __enter__(self) -> "McpClient":
        self.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    # ------------------------------------------------------------------ transport

    def _send(self, msg: dict[str, Any]) -> None:
        if not self.alive or self.proc is None or self.proc.stdin is None:
            raise McpError(f"{self.cfg.name}: server not running" + self._stderr_hint())
        data = (json.dumps(msg, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
        with self._write_lock:
            try:
                self.proc.stdin.write(data)
                self.proc.stdin.flush()
            except (BrokenPipeError, OSError) as e:
                raise McpError(f"{self.cfg.name}: server stopped ({e})" + self._stderr_hint()) from e

    def _stderr_hint(self) -> str:
        return f" — stderr: {self.stderr_tail[-1][:200]}" if self.stderr_tail else ""

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        self._send({"jsonrpc": "2.0", "method": method, **({"params": params} if params is not None else {})})

    def request(self, method: str, params: dict[str, Any] | None = None, timeout: float | None = None) -> dict[str, Any]:
        with self._lock:
            self._next_id += 1
            rid = self._next_id
            q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=1)
            self._pending[rid] = q
        self.requests_sent.append(method)
        try:
            self._send({"jsonrpc": "2.0", "id": rid, "method": method, **({"params": params} if params is not None else {})})
            try:
                msg = q.get(timeout=timeout if timeout is not None else self.cfg.timeout_s)
            except queue.Empty:
                try:
                    self.notify("notifications/cancelled", {"requestId": rid, "reason": "timeout"})
                except McpError:
                    pass
                raise McpTimeout(f"{self.cfg.name}: no answer to {method} within "
                                 f"{timeout if timeout is not None else self.cfg.timeout_s:g} s") from None
        finally:
            with self._lock:
                self._pending.pop(rid, None)
        if "error" in msg:
            err = msg["error"] if isinstance(msg["error"], dict) else {"message": str(msg["error"])}
            raise McpError(f"{self.cfg.name}: {method} failed: {str(err.get('message', '?'))[:300]}")
        res = msg.get("result")
        if not isinstance(res, dict):
            raise McpError(f"{self.cfg.name}: {method}: invalid result")
        return res

    def _read_stdout(self) -> None:
        proc = self.proc
        assert proc is not None and proc.stdout is not None
        while not self._closed.is_set():
            line = proc.stdout.readline(MAX_LINE_BYTES + 1)
            if not line:
                break
            if len(line) > MAX_LINE_BYTES:
                self.stderr_tail.append("[qce] message too large: server stopped")
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                break
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                self.stderr_tail.append("[qce] non-JSON line on stdout ignored")
                continue
            if isinstance(msg, dict):
                self._dispatch(msg)
        with self._lock:
            for q in self._pending.values():
                q.put({"error": {"code": -32000, "message": "server stopped" + self._stderr_hint()}})

    def _read_stderr(self) -> None:
        proc = self.proc
        assert proc is not None and proc.stderr is not None
        for raw in iter(lambda: proc.stderr.readline(4096), b""):
            self.stderr_tail.append(raw.decode("utf-8", "replace").rstrip())

    def _dispatch(self, msg: dict[str, Any]) -> None:
        if "method" in msg:
            method = msg.get("method")
            if "id" in msg:  # request from the server to the client
                if method == "ping":
                    reply: dict[str, Any] = {"jsonrpc": "2.0", "id": msg["id"], "result": {}}
                else:
                    reply = {"jsonrpc": "2.0", "id": msg["id"],
                             "error": {"code": -32601, "message": f"{method}: not supported by this client"}}
                try:
                    self._send(reply)
                except McpError:
                    pass
            elif method == "notifications/tools/list_changed":
                self.list_changed = True
            return
        rid = msg.get("id")
        with self._lock:
            q = self._pending.get(rid) if isinstance(rid, int) else None
        if q is not None:
            try:
                q.put_nowait(msg)
            except queue.Full:
                pass

    # ------------------------------------------------------------------ MCP

    def list_tools(self, max_pages: int = 20) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        cursor = None
        for _ in range(max_pages):
            res = self.request("tools/list", {"cursor": cursor} if cursor else {})
            page = res.get("tools")
            if not isinstance(page, list):
                raise McpError(f"{self.cfg.name}: tools/list: invalid list")
            tools += [t for t in page if isinstance(t, dict) and isinstance(t.get("name"), str)]
            cursor = res.get("nextCursor")
            if not cursor:
                break
        self.list_changed = False
        return tools

    def call_tool(self, name: str, arguments: dict[str, Any], timeout: float | None = None) -> dict[str, Any]:
        return self.request("tools/call", {"name": name, "arguments": arguments}, timeout=timeout)


def wait_for(cond: Any, timeout: float) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()
