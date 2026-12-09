"""File access policy: confinement to the workspace, sensitive files, limits.

Every path resolution goes through `Workspace.resolve()`:
- relative paths resolved from the workspace root, absolute ones accepted only if they are inside it;
- `..` and symbolic links resolved (realpath) BEFORE checking: a link leaving the workspace is refused;
- sensitive files (secrets, keys, password databases) refused by default.
"""
from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass, field
from pathlib import Path


class AccessDenied(Exception):
    """Access denied by the policy (outside the workspace, sensitive, too large…)."""


# File or folder names never read (case-insensitive comparison, fnmatch patterns).
SENSITIVE_PATTERNS: tuple[str, ...] = (
    ".env", ".env.*", "*.env", ".envrc", ".netrc", ".npmrc", ".pypirc", ".git-credentials",
    "*.pem", "*.key", "*.p12", "*.pfx", "*.keystore", "*.jks", "*.kdbx",
    "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", "known_hosts", "authorized_keys",
    "credentials", "credentials.*", "secrets.*", "*secret*.json", "*.tfstate", "*.tfvars",
    "service-account*.json", ".htpasswd", "shadow", "passwd",
)
# Explicit exception: configuration templates without secrets.
SENSITIVE_ALLOW: tuple[str, ...] = (".env.example", ".env.sample", ".env.template")
SENSITIVE_DIRS: tuple[str, ...] = (".ssh", ".gnupg", ".aws", ".kube", ".docker")
# Folders not walked by search and recursive listing (large or internal).
SKIP_DIRS: tuple[str, ...] = (".git", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache",
                              ".pytest_cache", ".ruff_cache", "dist", "build", ".next", "Packages")


@dataclass(frozen=True)
class Limits:
    max_read_bytes: int = 64_000        # max size of a readable file
    max_read_lines: int = 80            # lines returned per read (4,096 context)
    max_line_chars: int = 400           # max length of a returned line
    max_list_entries: int = 200
    max_list_depth: int = 3
    max_search_results: int = 40
    max_search_files: int = 5_000
    max_search_file_bytes: int = 1_000_000
    max_tool_output_chars: int = 3_000  # max tool output sent to the model (≈ 1,000 tokens)
    max_iterations: int = 8
    git_timeout_s: float = 10.0


@dataclass
class Workspace:
    root: Path
    limits: Limits = field(default_factory=Limits)
    allow_sensitive: bool = False

    def __post_init__(self) -> None:
        self.root = Path(os.path.realpath(self.root))
        if not self.root.is_dir():
            raise ValueError(f"workspace not found: {self.root}")

    def resolve(self, path: str | os.PathLike[str] = ".") -> Path:
        raw = Path(os.path.expanduser(str(path))) if str(path).startswith("~") else Path(str(path))
        candidate = raw if raw.is_absolute() else self.root / raw
        real = Path(os.path.realpath(candidate))
        if real != self.root and self.root not in real.parents:
            raise AccessDenied(f"outside the working folder: {path}. To act in another folder, the user must "
                               "open it as the working folder (explicit permission); do not create a copy here.")
        if not self.allow_sensitive:
            self.check_not_sensitive(real)
        return real

    def check_not_sensitive(self, real: Path) -> None:
        rel_parts = real.relative_to(self.root).parts if real != self.root else ()
        for part in rel_parts[:-1]:
            if part.lower() in SENSITIVE_DIRS:
                raise AccessDenied(f"sensitive folder: {part}")
        name = real.name.lower()
        if rel_parts and rel_parts[-1].lower() in SENSITIVE_DIRS:
            raise AccessDenied(f"sensitive folder: {real.name}")
        if name in SENSITIVE_ALLOW:
            return
        if any(fnmatch.fnmatch(name, pat) for pat in SENSITIVE_PATTERNS):
            raise AccessDenied(f"sensitive file denied by default: {real.name}")

    def is_sensitive(self, real: Path) -> bool:
        try:
            self.check_not_sensitive(real)
            return False
        except AccessDenied:
            return True

    def rel(self, real: Path) -> str:
        return "." if real == self.root else real.relative_to(self.root).as_posix()

    def describe(self) -> str:
        lim = self.limits
        return (
            f"Workspace: {self.root}\n"
            f"Mode: READ-ONLY (no writes, no arbitrary commands)\n"
            f"Tools: list_directory, read_file, search_text, git_inspect (fixed actions: status, log, branches, diff_stat)\n"
            f"Sensitive files: {'ALLOWED (--allow-sensitive)' if self.allow_sensitive else 'denied (.env, keys, credentials…)'}\n"
            f"Limits: read {lim.max_read_bytes // 1000} KB / {lim.max_read_lines} lines, "
            f"{lim.max_search_results} search results, output {lim.max_tool_output_chars} characters, "
            f"{lim.max_iterations} iterations"
        )
