"""Write tools: every call produces a PROPOSAL (diff), never a direct write.

Cycle: proposal (diff computed, nothing is written) → mandatory human approval → atomic
apply, after checking that the target has not changed since the proposal → recorded in the
backup log (undoable).

Forbidden: outside the workspace, sensitive files, `.git/`, writing through a symbolic link,
silent overwrite (create_file on an existing file without overwrite=true), files that are too large.
"""
from __future__ import annotations

import difflib
import fnmatch
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..permissions import AccessDenied, Workspace
from ..permissions.checkpoints import Change, CheckpointStore, atomic_write, file_sha, sha256_bytes
from .readonly import Tool, ToolError, suggest_paths

MAX_WRITE_BYTES = 100_000
MAX_DIFF_LINES = 400
LINE_PREFIX_RE = re.compile(r"^\s*\d+\| ?", re.MULTILINE)  # line numbers copied from read_file


@dataclass
class Proposal:
    tool: str
    op: str                          # mkdir | create | edit | overwrite
    rel: str
    real: Path
    before: bytes | None
    after: bytes | None
    diff: str
    summary: str
    new_dirs: list[Path] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def before_sha(self) -> str | None:
        return sha256_bytes(self.before) if self.before is not None else None


def unified_diff(rel: str, before: bytes | None, after: bytes | None) -> str:
    if before is None and after == b"":
        return f"--- /dev/null\n+++ b/{rel}\n(empty file, 0 bytes)\n"
    a = before.decode("utf-8", "replace").splitlines(keepends=True) if before is not None else []
    b = after.decode("utf-8", "replace").splitlines(keepends=True) if after is not None else []
    lines = list(difflib.unified_diff(a, b, fromfile="/dev/null" if before is None else f"a/{rel}",
                                      tofile=f"b/{rel}", n=3))
    lines = [ln if ln.endswith("\n") else ln + "\n\\ No newline at end of file\n" for ln in lines]
    if len(lines) > MAX_DIFF_LINES:
        lines = lines[:MAX_DIFF_LINES] + [f"… diff truncated for display ({len(lines)} lines)\n"]
    return "".join(lines)


def closest_region(text: str, needle: str, max_chars: int = 600) -> str:
    """Block of the file closest to `needle` (same number of lines, ±1), with line numbers."""
    lines = text.splitlines()
    target = [ln.strip() for ln in needle.strip("\n").splitlines()]
    if not lines or not target:
        return ""
    best, best_i, best_n = 0.0, 0, len(target)
    for n in {max(1, len(target) - 1), len(target), len(target) + 1}:
        for i in range(0, max(1, len(lines) - n + 1)):
            window = [ln.strip() for ln in lines[i:i + n]]
            r = difflib.SequenceMatcher(None, "\n".join(window), "\n".join(target), autojunk=False).ratio()
            if r > best:
                best, best_i, best_n = r, i, n
    if best < 0.5:
        return ""
    block = "\n".join(f"{best_i + k + 1:>5}| {lines[best_i + k]}" for k in range(best_n) if best_i + k < len(lines))
    if len(block) > max_chars:
        block = block[:max_chars] + " …"
    return f" Closest passage (lines {best_i + 1}-{best_i + best_n}, similarity {best:.0%}):\n{block}\n"


def occurrences(text: str, needle: str, limit: int = 4) -> str:
    """Lines of the occurrences, with the previous line as possible context."""
    lines = text.splitlines()
    out, start = [], 0
    while len(out) < limit:
        i = text.find(needle, start)
        if i < 0:
            break
        ln = text.count("\n", 0, i) + 1
        prev = lines[ln - 2].strip() if ln >= 2 else "(start of file)"
        out.append(f"line {ln} (preceded by \"{prev[:60]}\")")
        start = i + max(1, len(needle))
    return "; ".join(out)


# Line-number edits (replace_lines / insert_lines) are where a range off by one line duplicates or
# drops a closing "}" or "</div>". The structure balance check rejects those before the human sees them.
_PROSE_EXT = {".md", ".markdown", ".txt", ".rst", ".csv", ".tsv", ".log", ""}
_TAG_EXT = {".html", ".htm", ".xml", ".vue", ".svelte", ".svg"}
_VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr",
              "param", "keygen", "command"}
_STRING_RE = re.compile(r'"(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\'|`(?:[^`\\]|\\.)*`')
_TAG_RE = re.compile(r"<(/?)([a-zA-Z][\w:-]*)\b[^<>]*?(/?)>")
_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)


def structure_balance(rel: str, text: str) -> dict[str, int]:
    """Net count of ( [ { (and of HTML/XML tags for markup files); strings are ignored. {} for prose files."""
    ext = os.path.splitext(rel)[1].lower()
    if ext in _PROSE_EXT:
        return {}
    code = _STRING_RE.sub('""', _COMMENT_RE.sub("", text) if ext in _TAG_EXT else text)
    bal = {"()": code.count("(") - code.count(")"), "[]": code.count("[") - code.count("]"),
           "{}": code.count("{") - code.count("}")}
    if ext in _TAG_EXT:
        for close, name, selfclose in _TAG_RE.findall(_COMMENT_RE.sub("", text)):
            name = name.lower()
            if selfclose or name in _VOID_TAGS:
                continue
            bal[f"<{name}>"] = bal.get(f"<{name}>", 0) + (-1 if close else 1)
    return {k: v for k, v in bal.items() if v}


def check_structure(rel: str, before: str, after: str, lines: list[str], start: int, end: int) -> None:
    """Rejects a line-number edit that changes the bracket / tag balance, showing the lines around the range."""
    b, a = structure_balance(rel, before), structure_balance(rel, after)
    if a == b:
        return
    keys = sorted(set(a) | set(b))
    delta = ", ".join(f"{k} {a.get(k, 0) - b.get(k, 0):+d}" for k in keys if a.get(k, 0) != b.get(k, 0))
    lo, hi = max(1, start - 2), min(len(lines), end + 2)
    shown = "\n".join(f"{i:>5}| {lines[i - 1].rstrip()}" + ("   <- in the range" if start <= i <= end else "")
                      for i in range(lo, hi + 1))
    raise ToolError(f"rejected: this edit changes the balance of brackets/tags in {rel} ({delta}). The line range is "
                    f"probably off by one: the new text duplicates or drops a line at the edge of the range.\n"
                    f"Current lines {lo}-{hi}:\n{shown}\nFix start_line/end_line (or the text) so the edit stays "
                    "balanced. To change the structure on purpose, use edit_file with the exact old text.")


REALIGN_WINDOW = 3
SIMILAR_LINE = 0.75


def _similar(a: str, b: str) -> bool:
    a, b = a.strip(), b.strip()
    return a == b or difflib.SequenceMatcher(None, a, b).ratio() >= SIMILAR_LINE


def _covered_in_order(removed: list[str], new_lines: list[str]) -> bool:
    """Every removed line has a similar line in the new text, in the same order (each new line used once)."""
    j = 0
    for r in removed:
        while j < len(new_lines) and not _similar(r, new_lines[j]):
            j += 1
        if j == len(new_lines):
            return False
        j += 1
    return True


def realign_range(rel: str, lines: list[str], start: int, end: int, block: str) -> tuple[int, int] | None:
    """Nearby range (±REALIGN_WINDOW) where `block` keeps the bracket/tag balance, or None.

    Only used when the requested range breaks the balance (a range off by one or more lines) and `block` is
    balanced on its own. A candidate must not delete any non-blank line without a similar line in `block`,
    in the same order (no content is lost silently). The best one rewrites the most existing lines, then is
    the closest to the request; a tie → None.
    """
    before = "".join(lines)
    target = structure_balance(rel, before)
    new_lines = [ln for ln in block.splitlines() if ln.strip()]
    n, scored = len(lines), []
    for s in range(max(1, start - REALIGN_WINDOW), min(n, start + REALIGN_WINDOW) + 1):
        for e in range(max(s, end - REALIGN_WINDOW), min(n, end + REALIGN_WINDOW) + 1):
            if (s, e) == (start, end):
                continue
            removed = [ln for ln in lines[s - 1:e] if ln.strip()]
            if not _covered_in_order(removed, new_lines):
                continue
            if structure_balance(rel, "".join(lines[:s - 1]) + block + "".join(lines[e:])) != target:
                continue
            scored.append((len(removed), -(abs(s - start) + abs(e - end)), s, e))
    if not scored:
        return None
    scored.sort(reverse=True)
    if len(scored) > 1 and scored[0][:2] == scored[1][:2]:
        return None
    return scored[0][2], scored[0][3]


def _indent(line: str) -> str:
    return line[: len(line) - len(line.lstrip(" \t"))]


def whitespace_tolerant_replace(text: str, old: str, new: str) -> str | None:
    """Replaces a block of lines equal to `old` up to whitespace (start/end of line), if it is UNIQUE.

    The new text is re-indented: the indentation of the first line of `old` is replaced by
    the file's. Returns the modified text, None if there is no match, "AMBIGUOUS:n" if n > 1.
    """
    old_lines = [ln for ln in old.strip("\n").split("\n")]
    if not any(ln.strip() for ln in old_lines):
        return None
    lines = text.splitlines(keepends=True)
    n = len(old_lines)
    hits = [i for i in range(len(lines) - n + 1)
            if all(lines[i + j].strip() == old_lines[j].strip() for j in range(n))]
    if not hits:
        return None
    if len(hits) > 1:
        return f"AMBIGUOUS:{len(hits)}"
    i = hits[0]
    file_indent, old_indent = _indent(lines[i]), _indent(old_lines[0])
    out = []
    for ln in new.strip("\n").split("\n"):
        if ln.startswith(old_indent):
            out.append(file_indent + ln[len(old_indent):] if ln.strip() else "")
        else:
            out.append(file_indent + ln.lstrip(" \t") if ln.strip() else "")
    block = "".join(lines[i:i + n])
    newline = "\n" if block.endswith("\n") else ""
    return "".join(lines[:i]) + "\n".join(out) + newline + "".join(lines[i + n:])


class WriteTools:
    def __init__(self, ws: Workspace, store: CheckpointStore, protected: list[str] | None = None) -> None:
        self.ws = ws
        self.store = store
        self.protected = list(protected or [])  # relative glob patterns (e.g. tests in fix mode)
        self.applied: list[Change] = []

    # ------------------------------------------------------------------ target

    def _target(self, path: str) -> tuple[Path, str]:
        if not path or "\0" in path:
            raise ToolError("empty or invalid path")
        raw = Path(path)
        candidate = raw if raw.is_absolute() else self.ws.root / raw
        # No writing through a symbolic link (even an internal one): the target must be explicit.
        probe = candidate
        while True:
            if probe.is_symlink():
                raise AccessDenied(f"writing through a symbolic link is not allowed: {path}")
            if probe.parent == probe or probe == self.ws.root:
                break
            probe = probe.parent
        real = self.ws.resolve(path)  # confinement + sensitive files
        rel = self.ws.rel(real)
        if rel == "." or rel.split("/")[0] == ".git" or "/.git/" in f"/{rel}/":
            raise AccessDenied(f"writing forbidden in {rel}")
        if any(fnmatch.fnmatch(rel, pat) for pat in self.protected):
            raise AccessDenied(f"{rel} is protected in this mode (test files): fix the code, not the tests")
        return real, rel

    def _missing_dirs(self, d: Path) -> list[Path]:
        missing: list[Path] = []
        while not d.exists():
            missing.append(d)
            d = d.parent
        if not d.is_dir():
            raise ToolError(f"{self.ws.rel(d)} exists and is not a folder")
        return list(reversed(missing))

    # ------------------------------------------------------------------ propositions

    def create_directory(self, path: str) -> Proposal | str:
        real, rel = self._target(path)
        if real.is_dir():
            return f"the folder {rel}/ already exists (no change)"
        if real.exists():
            raise ToolError(f"{rel} already exists and is not a folder")
        dirs = self._missing_dirs(real)
        listing = "".join(f"+ {self.ws.rel(d)}/\n" for d in dirs)
        return Proposal("create_directory", "mkdir", rel, real, None, None, listing, f"create the folder {rel}/", new_dirs=dirs)

    def create_file(self, path: str, content: str, overwrite: bool = False) -> Proposal:
        real, rel = self._target(path)
        data = content.encode("utf-8")
        if len(data) > MAX_WRITE_BYTES:
            raise ToolError(f"content too large ({len(data)} bytes > {MAX_WRITE_BYTES} bytes)")
        if real.is_dir():
            raise ToolError(f"{rel} is a folder")
        before = real.read_bytes() if real.exists() else None
        if before is not None and not overwrite:
            raise ToolError(f"{rel} already exists: use edit_file to modify it, or overwrite=true to "
                            "replace it entirely (full diff submitted for approval)")
        if before == data:
            raise ToolError(f"{rel} already contains exactly this content")
        dirs = self._missing_dirs(real.parent)
        op = "overwrite" if before is not None else "create"
        n = content.count("\n") + (0 if content.endswith("\n") or not content else 1)
        summary = f"{'replace' if before is not None else 'create'} {rel} ({n} lines)"
        return Proposal("create_file", op, rel, real, before, data, unified_diff(rel, before, data), summary, new_dirs=dirs)

    def edit_file(self, path: str, old_text: str, new_text: str, replace_all: bool = False) -> Proposal:
        real, rel = self._target(path)
        if not real.is_file():
            raise ToolError(f"file not found: {rel}{suggest_paths(self.ws, rel) or ' (use create_file to create it)'}")
        before = real.read_bytes()
        text = before.decode("utf-8")
        notes: list[str] = []
        if not old_text:
            raise ToolError("empty old_text: copy exactly the passage to replace")
        count = text.count(old_text)
        if count == 0 and LINE_PREFIX_RE.search(old_text):
            # Tolerance: the model copied the line numbers from read_file.
            old_text = LINE_PREFIX_RE.sub("", old_text)
            new_text = LINE_PREFIX_RE.sub("", new_text)
            count = text.count(old_text)
            notes.append("line numbers removed from old_text/new_text")
        if count == 0:
            fuzzy = whitespace_tolerant_replace(text, old_text, new_text)
            if isinstance(fuzzy, str) and fuzzy.startswith("AMBIGUOUS:"):
                raise ToolError(f"old_text matches (up to whitespace) {fuzzy[10:]} places in {rel}: add some context")
            if fuzzy is None:
                raise ToolError(f"old_text not found in {rel}.{closest_region(text, old_text)} Copy the exact "
                                "passage, or use replace_lines with the line numbers")
            after_text = fuzzy
            notes.append("whitespace-tolerant match: indentation of the new text adjusted (check the diff)")
            data = after_text.encode("utf-8")
            summary = f"edit {rel} (1 replacement, whitespace-tolerant match)"
            return Proposal("edit_file", "edit", rel, real, before, data, unified_diff(rel, before, data), summary, notes=notes)
        if count > 1 and not replace_all:
            raise ToolError(f"old_text appears {count} times in {rel}: {occurrences(text, old_text)}. Add a "
                            "neighboring line to old_text to make it unique, or use insert_lines with a line number")
        after_text = text.replace(old_text, new_text) if replace_all else text.replace(old_text, new_text, 1)
        if after_text == text:
            raise ToolError("no change (old_text identical to new_text)")
        data = after_text.encode("utf-8")
        if len(data) > MAX_WRITE_BYTES:
            raise ToolError(f"resulting file too large ({len(data)} bytes)")
        summary = f"edit {rel} ({count if replace_all else 1} replacement(s))"
        return Proposal("edit_file", "edit", rel, real, before, data, unified_diff(rel, before, data), summary, notes=notes)

    def insert_lines(self, path: str, after_line: int, text: str) -> Proposal:
        """Inserts `text` after line `after_line` (0 = start of file), numbers as read by read_file."""
        real, rel = self._target(path)
        if not real.is_file():
            raise ToolError(f"file not found: {rel}{suggest_paths(self.ws, rel)}")
        before = real.read_bytes()
        lines = before.decode("utf-8").splitlines(keepends=True)
        if not 0 <= after_line <= len(lines):
            raise ToolError(f"after_line must be between 0 and {len(lines)} (the file has {len(lines)} lines)")
        if not text.strip():
            raise ToolError("empty text")
        block = text if text.endswith("\n") else text + "\n"
        if after_line and not lines[after_line - 1].endswith("\n"):
            block = "\n" + block
        new_text = "".join(lines[:after_line]) + block + "".join(lines[after_line:])
        check_structure(rel, "".join(lines), new_text, lines, after_line, after_line + 1)
        data = new_text.encode("utf-8")
        if len(data) > MAX_WRITE_BYTES:
            raise ToolError(f"resulting file too large ({len(data)} bytes)")
        n = block.strip("\n").count("\n") + 1
        summary = f"insert {n} line(s) in {rel} after line {after_line}"
        return Proposal("insert_lines", "edit", rel, real, before, data, unified_diff(rel, before, data), summary)

    def replace_lines(self, path: str, start_line: int, end_line: int, text: str) -> Proposal:
        """Replaces lines start_line..end_line (inclusive, read_file numbers) with `text` (empty = deletion)."""
        real, rel = self._target(path)
        if not real.is_file():
            raise ToolError(f"file not found: {rel}{suggest_paths(self.ws, rel)}")
        before = real.read_bytes()
        lines = before.decode("utf-8").splitlines(keepends=True)
        if not 1 <= start_line <= end_line <= len(lines):
            raise ToolError(f"invalid lines: need 1 ≤ start_line ≤ end_line ≤ {len(lines)}")
        block = "" if not text else (text if text.endswith("\n") else text + "\n")
        new_text = "".join(lines[: start_line - 1]) + block + "".join(lines[end_line:])
        data = new_text.encode("utf-8")
        if data == before:
            raise ToolError("no change: the given text is identical to the replaced lines")
        notes: list[str] = []
        if structure_balance(rel, new_text) != structure_balance(rel, "".join(lines)):
            # Realign only a self-contained block: an unbalanced text would be "compensated" by deleting
            # an existing opener or closer elsewhere.
            fixed = realign_range(rel, lines, start_line, end_line, block) \
                if block and not structure_balance(rel, block) else None
            if fixed is None:
                check_structure(rel, "".join(lines), new_text, lines, start_line, end_line)  # raises
            else:
                notes.append(f"line range adjusted from {start_line}-{end_line} to {fixed[0]}-{fixed[1]}: the requested "
                             "range broke the bracket/tag balance (check the diff)")
                start_line, end_line = fixed
                new_text = "".join(lines[: start_line - 1]) + block + "".join(lines[end_line:])
                data = new_text.encode("utf-8")
        if len(data) > MAX_WRITE_BYTES:
            raise ToolError(f"resulting file too large ({len(data)} bytes)")
        summary = (f"replace lines {start_line}-{end_line} of {rel}" + (" (deletion)" if not block else "")
                   + (" (range adjusted)" if notes else ""))
        return Proposal("replace_lines", "edit", rel, real, before, data, unified_diff(rel, before, data), summary,
                        notes=notes)

    # ------------------------------------------------------------------ application

    def apply(self, p: Proposal) -> list[Change]:
        """Applies an APPROVED proposal. Refuses if the target changed since the proposal."""
        current = p.real.read_bytes() if p.real.is_file() else None
        if p.op != "mkdir" and (sha256_bytes(current) if current is not None else None) != p.before_sha:
            raise ToolError(f"{p.rel} changed since the proposal: nothing was written, re-read the file")
        changes: list[Change] = []
        for d in p.new_dirs:
            if not d.exists():
                d.mkdir()
                changes.append(self.store.record("mkdir", d, None, None, None))
        if p.op != "mkdir":
            assert p.after is not None
            mode = p.real.stat().st_mode & 0o777 if p.real.exists() else None
            atomic_write(p.real, p.after, mode)
            if file_sha(p.real) != sha256_bytes(p.after):
                raise ToolError(f"post-write check failed for {p.rel}")
            changes.append(self.store.record(p.op, p.real, p.before, mode, p.after, tool=p.tool))
        self.applied.extend(changes)
        return changes

    # ------------------------------------------------------------------ schemas

    def tools(self) -> dict[str, Tool]:
        specs = [
            Tool("create_directory", "Proposes creating a folder (with its parents) in the workspace. Subject to approval.",
                 {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
                 self.create_directory, read_only=False),
            Tool("create_file", "Proposes creating a text file (parent folders created if needed). Fails if the file "
                 "exists, unless overwrite=true. Subject to approval with a diff.",
                 {"type": "object", "properties": {
                     "path": {"type": "string"}, "content": {"type": "string", "description": "Full content of the file", "maxLength": MAX_WRITE_BYTES},
                     "overwrite": {"type": "boolean"}}, "required": ["path", "content"]},
                 self.create_file, read_only=False),
            Tool("edit_file", "Proposes replacing an exact, unique passage of an existing file (old_text → new_text). "
                 "Subject to approval with a diff.",
                 {"type": "object", "properties": {
                     "path": {"type": "string"},
                     "old_text": {"type": "string", "description": "Exact current passage", "maxLength": MAX_WRITE_BYTES},
                     "new_text": {"type": "string", "description": "Replacement text", "maxLength": MAX_WRITE_BYTES},
                     "replace_all": {"type": "boolean"}}, "required": ["path", "old_text", "new_text"]},
                 self.edit_file, read_only=False),
            Tool("insert_lines", "Proposes inserting text after a given line (number read with read_file; 0 = start). "
                 "Subject to approval with a diff.",
                 {"type": "object", "properties": {
                     "path": {"type": "string"}, "after_line": {"type": "integer", "minimum": 0},
                     "text": {"type": "string", "maxLength": MAX_WRITE_BYTES}}, "required": ["path", "after_line", "text"]},
                 self.insert_lines, read_only=False),
            Tool("replace_lines", "Proposes replacing lines start_line to end_line (inclusive, numbers read with "
                 "read_file) with text — ideal for rewriting a function or a block. Subject to approval with a diff.",
                 {"type": "object", "properties": {
                     "path": {"type": "string"}, "start_line": {"type": "integer", "minimum": 1},
                     "end_line": {"type": "integer", "minimum": 1},
                     "text": {"type": "string", "maxLength": MAX_WRITE_BYTES}},
                  "required": ["path", "start_line", "end_line", "text"]},
                 self.replace_lines, read_only=False),
        ]
        return {t.name: t for t in specs}


def describe_proposal(p: Proposal) -> str:
    """Text shown to the user before approval."""
    head = f"Proposal: {p.summary}"
    if p.new_dirs and p.op != "mkdir":
        head += "\nFolders created: " + ", ".join(d.name + "/" for d in p.new_dirs)
    if p.op == "overwrite":
        head += "\n⚠ FULL REPLACEMENT of an existing file"
    for n in p.notes:
        head += f"\nNote: {n}"
    return f"{head}\n{p.diff}"


def proposal_meta(p: Proposal) -> dict[str, Any]:
    return {"op": p.op, "path": p.rel, "before_sha": p.before_sha,
            "after_sha": sha256_bytes(p.after) if p.after is not None else None,
            "diff_lines": p.diff.count("\n"), "new_dirs": [os.path.basename(d) for d in p.new_dirs]}
