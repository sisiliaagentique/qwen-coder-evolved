"""Read-only tools: list, read, search, inspect Git.

None of these tools writes. Git is called with a CLOSED list of actions, options that
neutralize anything a repository could run (hooks, fsmonitor, pager, external diff, textconv),
without global configuration, and under `sandbox-exec` forbidding any write and the network.
"""
from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..permissions import SKIP_DIRS, AccessDenied, Workspace


class ToolError(Exception):
    """Execution or argument error, sent back to the model as a tool result."""


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    func: Callable[..., str]
    read_only: bool = True
    # Own argument validation (MCP tools: the server's JSON Schema); raises ValueError on invalid arguments.
    validate: Callable[[Any], dict[str, Any]] | None = None

    def schema(self) -> dict[str, Any]:
        return {"type": "function", "function": {"name": self.name, "description": self.description, "parameters": self.parameters}}


# --------------------------------------------------------------------------- argument validation


def validate_args(tool: Tool, args: Any) -> dict[str, Any]:
    """Strict validation (subset of JSON Schema) with safe coercion of integers/booleans written as text."""
    if tool.validate is not None:
        try:
            return tool.validate(args)
        except ValueError as e:
            raise ToolError(str(e)) from e
    if not isinstance(args, dict):
        raise ToolError("arguments must be a JSON object")
    props: dict[str, Any] = tool.parameters.get("properties", {})
    unknown = sorted(set(args) - set(props))
    if unknown:
        raise ToolError(f"unknown argument(s): {', '.join(unknown)} (expected: {', '.join(props)})")
    for req in tool.parameters.get("required", []):
        if req not in args:
            raise ToolError(f"missing required argument: {req}")
    out: dict[str, Any] = {}
    for key, val in args.items():
        spec = props[key]
        typ = spec.get("type")
        if typ == "integer":
            if isinstance(val, str) and re.fullmatch(r"-?\d+", val.strip()):
                val = int(val)
            if not isinstance(val, int) or isinstance(val, bool):
                raise ToolError(f"{key} must be an integer")
            if "minimum" in spec and val < spec["minimum"]:
                raise ToolError(f"{key} must be ≥ {spec['minimum']}")
            if "maximum" in spec and val > spec["maximum"]:
                val = spec["maximum"]  # capped rather than refused
        elif typ == "boolean":
            if isinstance(val, str) and val.lower() in {"true", "false"}:
                val = val.lower() == "true"
            if not isinstance(val, bool):
                raise ToolError(f"{key} must be a boolean")
        elif typ == "string":
            if not isinstance(val, str):
                raise ToolError(f"{key} must be a string")
            max_len = int(spec.get("maxLength", 500))  # 500 by default (paths, queries); content: see schema
            if len(val) > max_len:
                raise ToolError(f"{key} too long ({len(val)} characters, {max_len} max)")
        if "enum" in spec and val not in spec["enum"]:
            raise ToolError(f"{key} must be one of: {', '.join(map(str, spec['enum']))}")
        out[key] = val
    return out


# --------------------------------------------------------------------------- utilities


def _is_binary(path: Path) -> bool:
    with path.open("rb") as f:
        return b"\0" in f.read(8192)


def _clip(line: str, n: int) -> str:
    line = line.rstrip("\n")
    return line if len(line) <= n else line[:n] + " …"


def _walk(ws: Workspace, start: Path) -> Any:
    """Walk without following symbolic links, skipping heavy or sensitive folders."""
    for dirpath, dirnames, filenames in os.walk(start, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not ws.is_sensitive(Path(dirpath, d)))
        for name in sorted(filenames):
            yield Path(dirpath, name)


def suggest_paths(ws: Workspace, path: str, limit: int = 5) -> str:
    """\"Did you mean\" suggestions: files with the same name elsewhere in the workspace."""
    name = Path(path).name
    if not name:
        return ""
    found: list[str] = []
    for i, f in enumerate(_walk(ws, ws.root)):
        if i > ws.limits.max_search_files:
            break
        if f.name == name and not f.is_symlink() and not ws.is_sensitive(f):
            found.append(ws.rel(f))
            if len(found) >= limit:
                break
    return f" — file(s) with this name in the workspace: {', '.join(found)}" if found else ""


# --------------------------------------------------------------------------- tools


def make_tools(ws: Workspace) -> dict[str, Tool]:
    lim = ws.limits

    def list_directory(path: str = ".", depth: int = 1) -> str:
        root = ws.resolve(path)
        if not root.is_dir():
            raise ToolError(f"not a folder: {path}")
        lines: list[str] = []
        truncated = False

        def visit(d: Path, level: int) -> None:
            nonlocal truncated
            try:
                entries = sorted(d.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
            except PermissionError:
                lines.append("  " * level + "[access denied by the system]")
                return
            for p in entries:
                if len(lines) >= lim.max_list_entries:
                    truncated = True
                    return
                indent = "  " * level
                if p.is_symlink():
                    target = os.path.realpath(p)
                    inside = Path(target) == ws.root or ws.root in Path(target).parents
                    lines.append(f"{indent}{p.name} -> {'internal link' if inside else 'external link (not followed)'}")
                elif p.is_dir():
                    skipped = p.name in SKIP_DIRS or ws.is_sensitive(p)
                    lines.append(f"{indent}{p.name}/" + (" (not walked)" if skipped else ""))
                    if not skipped and level + 1 < depth:
                        visit(p, level + 1)
                else:
                    tag = " (sensitive, unreadable)" if ws.is_sensitive(p) and not ws.allow_sensitive else ""
                    lines.append(f"{indent}{p.name}  [{p.stat().st_size} B]{tag}")

        visit(root, 0)
        head = f"{ws.rel(root)}/ (depth {depth})"
        return "\n".join([head, *lines] + (["… list truncated"] if truncated else [])) if lines else f"{head}\n(empty)"

    def read_file(path: str, start_line: int = 1, max_lines: int = lim.max_read_lines) -> str:
        p = ws.resolve(path)
        if p.is_dir():
            raise ToolError(f"{path} is a folder: use list_directory")
        if not p.is_file():
            raise ToolError(f"file not found: {path}{suggest_paths(ws, path)}")
        size = p.stat().st_size
        if size > lim.max_search_file_bytes:
            raise ToolError(f"file too large ({size} B > {lim.max_search_file_bytes} B)")
        if _is_binary(p):
            raise ToolError(f"binary file not readable: {path}")
        text = p.read_text(encoding="utf-8", errors="replace").splitlines()
        total = len(text)
        start = max(1, start_line)
        end = min(total, start + max(1, min(max_lines, lim.max_read_lines)) - 1)
        if start > total and total > 0:
            raise ToolError(f"start_line {start} is past the end ({total} lines)")
        # Cut on a line boundary to stay within the output budget, and say where to resume.
        budget = lim.max_tool_output_chars - 200
        body: list[str] = []
        used = 0
        last = start - 1
        for i in range(start, end + 1):
            line = f"{i:>5}| {_clip(text[i - 1], lim.max_line_chars)}"
            if body and used + len(line) + 1 > budget:
                break
            body.append(line)
            used += len(line) + 1
            last = i
        more = f" — UNREAD REMAINDER: call read_file with start_line={last + 1}" if last < total else ""
        return f"{ws.rel(p)} (lines {start}-{last} of {total}{more})\n" + "\n".join(body)

    def search_text(query: str, path: str = ".", regex: bool = False, case_sensitive: bool = False) -> str:
        root = ws.resolve(path)
        if not query:
            raise ToolError("empty query")
        flags = 0 if case_sensitive else re.IGNORECASE
        try:
            pat = re.compile(query if regex else re.escape(query), flags)
        except re.error as e:
            raise ToolError(f"invalid regular expression: {e}") from None
        files = [root] if root.is_file() else _walk(ws, root)
        results: list[str] = []
        scanned = 0
        for f in files:
            if f.is_symlink() or ws.is_sensitive(f):
                continue
            scanned += 1
            if scanned > lim.max_search_files:
                results.append(f"… stopped: more than {lim.max_search_files} files scanned")
                break
            try:
                if f.stat().st_size > lim.max_search_file_bytes or _is_binary(f):
                    continue
                with f.open(encoding="utf-8", errors="replace") as fh:
                    for n, line in enumerate(fh, 1):
                        if pat.search(line):
                            results.append(f"{ws.rel(f)}:{n}: {_clip(line.strip(), 200)}")
                            if len(results) >= lim.max_search_results:
                                return "\n".join(results + [f"… maximum of {lim.max_search_results} results reached"])
            except OSError:
                continue
        return "\n".join(results) if results else f"no result for {query!r} ({scanned} files scanned)"

    def git_inspect(action: str, max_count: int = 10) -> str:
        return run_git(ws, action, max_count)

    tools = [
        Tool("list_directory", "Lists the content of a workspace folder (files with size, subfolders).",
             {"type": "object", "properties": {
                 "path": {"type": "string", "description": "Path relative to the workspace (default \".\")"},
                 "depth": {"type": "integer", "minimum": 1, "maximum": lim.max_list_depth, "description": "Depth (1 to 3)"}},
              "required": []}, list_directory),
        Tool("read_file", "Reads a text file from the workspace, with line numbers, one window of lines at a time.",
             {"type": "object", "properties": {
                 "path": {"type": "string", "description": "Relative path of the file"},
                 "start_line": {"type": "integer", "minimum": 1, "description": "First line (default 1)"},
                 "max_lines": {"type": "integer", "minimum": 1, "maximum": lim.max_read_lines}},
              "required": ["path"]}, read_file),
        Tool("search_text", "Searches for text (or a regex) in the workspace files; returns path:line: excerpt.",
             {"type": "object", "properties": {
                 "query": {"type": "string", "description": "Text or regular expression to search for"},
                 "path": {"type": "string", "description": "Folder or file to search in (default \".\")"},
                 "regex": {"type": "boolean"}, "case_sensitive": {"type": "boolean"}},
              "required": ["query"]}, search_text),
        Tool("git_inspect", "Inspects the workspace Git repository read-only: status, log, branches or diff_stat.",
             {"type": "object", "properties": {
                 "action": {"type": "string", "enum": ["status", "log", "branches", "diff_stat"]},
                 "max_count": {"type": "integer", "minimum": 1, "maximum": 30, "description": "Number of commits for log"}},
              "required": ["action"]}, git_inspect),
    ]
    return {t.name: t for t in tools}


# --------------------------------------------------------------------------- read-only Git

GIT_SAFE = [
    "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-c", "core.pager=cat",
    "-c", "diff.external=", "-c", "color.ui=false", "-c", "core.untrackedCache=false", "--no-pager",
]
GIT_ACTIONS: dict[str, list[str]] = {
    "status": ["--no-optional-locks", "status", "--short", "--branch"],
    "log": ["log", "--no-color", "--date=short", "--format=%h %ad %s", "-n", "{n}"],  # without names or emails
    "branches": ["branch", "--list", "--format=%(HEAD) %(refname:short) %(objectname:short) %(subject)"],
    "diff_stat": ["--no-optional-locks", "diff", "--stat", "--no-ext-diff", "--no-textconv", "HEAD"],
}
GIT_READONLY_PROFILE = """(version 1)
(allow default)
(deny network*)
(deny file-write*)
(allow file-write* (literal "/dev/null"))
"""


def run_git(ws: Workspace, action: str, max_count: int = 10) -> str:
    if action not in GIT_ACTIONS:
        raise ToolError(f"Git action not allowed: {action}")
    git = shutil.which("git")
    if not git:
        raise ToolError("git not found")
    if not (ws.root / ".git").exists():
        raise ToolError("the workspace is not the root of a Git repository")
    args = [a.replace("{n}", str(max_count)) for a in GIT_ACTIONS[action]]
    argv = [git, *GIT_SAFE, "-C", str(ws.root), *args]
    with tempfile.TemporaryDirectory(prefix="qce-git-") as home:
        env = {"PATH": "/usr/bin:/bin:/opt/homebrew/bin", "HOME": home, "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0",
               "LANG": "C", "GIT_PAGER": "cat", "PAGER": "cat"}
        prof = None
        if platform.system() == "Darwin" and Path("/usr/bin/sandbox-exec").exists():
            prof = Path(home) / "ro.sb"
            prof.write_text(GIT_READONLY_PROFILE)  # written before the sandbox starts
            argv = ["/usr/bin/sandbox-exec", "-f", str(prof), *argv]
        try:
            r = subprocess.run(argv, capture_output=True, text=True, timeout=ws.limits.git_timeout_s,
                               env=env, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise ToolError("git: timed out") from None
    if r.returncode != 0:
        raise ToolError(f"git {action} failed: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout.strip() or f"(git {action}: no output)"


def describe_error(e: Exception) -> str:
    if isinstance(e, (AccessDenied, ToolError)):
        return f"ERROR: {e}"
    return f"Internal ERROR ({type(e).__name__}): {e}"
