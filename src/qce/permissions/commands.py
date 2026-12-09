"""Agent command policy: auto (sandbox), needs approval, or denied.

Principle: allowlist rather than a free shell. Every command runs WITHOUT a shell in the sandbox
(step 6). The level only decides whether human approval is needed before running.

- auto  : reading, compiling, tests, running the project's code — confined (no network, writes limited
          to the workspace, source files backed up and undoable).
- ask   : inline code (-c / -e), commands that modify files, dependency installs, network,
          Git writes or destructive Git, unknown program, path outside the workspace.
- deny  : privilege escalation, system install, keychain, publishing, wrappers that hide another
          command, sensitive files.
Language-agnostic: no toolchain is preferred.
"""
from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass
from pathlib import Path

from .policy import SENSITIVE_ALLOW, SENSITIVE_PATTERNS, Workspace


@dataclass(frozen=True)
class Decision:
    level: str          # auto | ask | deny
    reason: str
    category: str       # read | build-test | modify | dependencies | network | git | git-destructive | …
    network: bool = False
    destructive: bool = False


DENY = {
    "sudo", "su", "doas", "pkexec", "shutdown", "reboot", "halt", "launchctl", "systemctl", "crontab", "at",
    "osascript", "open", "security", "defaults", "systemsetup", "diskutil", "mkfs", "dd", "chown", "chgrp",
    "brew", "port", "apt", "apt-get", "yum", "dnf", "pacman", "snap", "softwareupdate", "mas",
    "ssh", "scp", "sftp", "rsync", "nc", "ncat", "netcat", "telnet", "ftp",
    "eval", "exec", "xargs", "nohup", "env", "time", "watch", "timeout", "nice", "caffeinate", "script",
    "kill", "killall", "pkill", "passwd", "dscl", "csrutil", "spctl", "xattr",
}
READ_ONLY = {
    "ls", "cat", "head", "tail", "wc", "grep", "egrep", "fgrep", "rg", "diff", "cmp", "sort", "uniq", "file",
    "stat", "pwd", "echo", "printf", "which", "tree", "du", "true", "false", "test", "basename", "dirname",
    "realpath", "cut", "tr", "column", "nl", "od", "hexdump", "xxd", "md5", "shasum", "sha256sum", "jq",
}
MODIFIES = {"rm", "rmdir", "mv", "cp", "ln", "chmod", "touch", "mkdir", "truncate", "patch", "tar", "unzip", "zip",
            "gzip", "gunzip", "install"}
NETWORK = {"curl", "wget", "npx", "pnpx", "bunx"}
# Run the project's code: auto in the sandbox, except inline code.
RUNNERS = {
    "python", "python3", "node", "deno", "bun", "ruby", "php", "perl", "lua", "luau", "java", "dotnet",
    "rustc", "clang", "clang++", "gcc", "g++", "cc", "c++", "javac", "kotlinc", "swiftc", "swift", "tsc",
    "make", "cmake", "ctest", "ninja", "meson", "go", "cargo", "npm", "pnpm", "yarn", "mvn", "gradle", "zig",
    "bash", "sh", "zsh", "pytest", "mypy", "ruff", "eslint", "prettier", "black", "shellcheck", "valgrind",
}
INLINE_FLAGS = {
    "python": {"-c"}, "python3": {"-c"}, "node": {"-e", "--eval", "-p", "--print"}, "ruby": {"-e"},
    "perl": {"-e", "-E"}, "php": {"-r"}, "bash": {"-c"}, "sh": {"-c"}, "zsh": {"-c"}, "deno": {"eval"},
    "lua": {"-e"}, "luau": {"-e"},
}
# Package manager subcommands that download / install.
INSTALL = {
    "npm": {"install", "i", "ci", "add", "update", "up", "upgrade", "uninstall", "remove", "rm", "link", "exec", "dlx"},
    "pnpm": {"install", "i", "add", "update", "remove", "dlx"}, "yarn": {"install", "add", "upgrade", "remove", "dlx"},
    "cargo": {"add", "install", "update", "fetch", "remove", "uninstall", "generate-lockfile"},
    "go": {"get", "install"}, "pip": {"install", "uninstall", "download"}, "pip3": {"install", "uninstall", "download"},
    "gem": {"install", "update"}, "deno": {"install", "add", "cache"}, "mvn": {"install", "deploy"},
}
PUBLISH = {"npm": {"publish", "login", "adduser", "token"}, "cargo": {"publish", "login", "yank", "owner"},
           "pnpm": {"publish"}, "yarn": {"publish", "npm"}, "gem": {"push"}, "twine": {"upload"}}
FORMATTERS_WRITING = {("cargo", "fmt"), ("go", "fmt"), ("black", ""), ("prettier", "--write"), ("ruff", "format"),
                      ("eslint", "--fix"), ("ruff", "--fix"), ("deno", "fmt")}
GIT_READ = {"status", "log", "diff", "show", "rev-parse", "ls-files", "blame", "describe", "shortlog", "grep",
            "cat-file", "ls-tree", "reflog", "whatchanged", "count-objects", "check-ignore", "version", "help"}
GIT_NETWORK = {"push", "pull", "fetch", "clone", "submodule", "remote", "ls-remote", "archive", "send-email", "request-pull"}
GIT_DESTRUCTIVE = {"reset", "clean", "restore", "rebase", "cherry-pick", "revert", "rm", "filter-branch", "filter-repo",
                   "gc", "prune", "checkout", "switch", "merge", "am", "apply", "stash", "worktree", "update-ref"}
GIT_WRITE = {"add", "commit", "init", "mv", "tag", "branch", "notes", "config"}


def _base(arg0: str) -> str:
    return os.path.basename(arg0)


def _sensitive(name: str) -> bool:
    n = os.path.basename(name).lower()
    return n not in SENSITIVE_ALLOW and any(fnmatch.fnmatch(n, p) for p in SENSITIVE_PATTERNS)


def _outside(ws: Workspace, cwd: Path, arg: str) -> bool:
    """Argument that looks like a path leaving the workspace (absolute, ~ or ..)."""
    val = arg.split("=", 1)[1] if arg.startswith("-") and "=" in arg else arg
    if not val or val.startswith("-") or "://" in val:
        return False
    if not (val.startswith(("/", "~")) or ".." in Path(val).parts):
        return False
    p = Path(os.path.expanduser(val))
    real = Path(os.path.realpath(p if p.is_absolute() else cwd / p))
    return real != ws.root and ws.root not in real.parents


def classify(argv: list[str], ws: Workspace, cwd: Path | None = None) -> Decision:
    cwd = cwd or ws.root
    prog = _base(argv[0])
    args = argv[1:]
    sub = next((a for a in args if not a.startswith("-")), "")

    if prog in DENY:
        return Decision("deny", f"\"{prog}\" is forbidden to the agent (privileges, system, raw network or wrapper)", "forbidden")
    if any(_sensitive(a) for a in args if not a.startswith("-")) and not ws.allow_sensitive:
        return Decision("deny", "argument pointing to a sensitive file (.env, key…)", "sensitive")
    if prog in PUBLISH and sub in PUBLISH[prog]:
        return Decision("deny", f"\"{prog} {sub}\" publishes to or authenticates with a registry", "publishing")
    if prog in {"pip", "pip3"} or (prog in {"python", "python3"} and args[:2] == ["-m", "pip"]):
        verb = args[2] if prog.startswith("python") and len(args) > 2 else sub
        if verb in INSTALL["pip"]:
            return Decision("ask", "installing Python packages (network)", "dependencies", network=True)
        return Decision("auto", "pip query", "read")
    outside = [a for a in args if _outside(ws, cwd, a)]
    writes = prog in MODIFIES or (prog == "sed" and any(a.startswith("-i") for a in args)) or prog in {"tee", "dd"}
    if outside and writes:
        return Decision("deny", f"write outside the working folder ({outside[0]}): open that folder as the working "
                        "folder to act there (explicit permission); the sandbox blocks any write elsewhere",
                        "outside-workspace")
    if outside and prog not in {"echo", "printf"}:
        return Decision("ask", f"path outside the workspace: {outside[0]}", "outside-workspace")

    if prog == "git":
        if any(a == "-c" or a.startswith("--exec-path") or a.startswith("--git-dir") for a in args):
            return Decision("deny", "git options -c / --git-dir / --exec-path are forbidden", "git")
        if sub in GIT_NETWORK:
            return Decision("ask", f"git {sub} accesses the network", "network", network=True)
        if sub == "config" and ("--global" in args or "--system" in args):
            return Decision("deny", "global git configuration is forbidden", "git")
        if sub == "branch" and not any(a in {"-d", "-D", "-m", "-M", "--delete", "--move", "-f", "--force"} for a in args) \
                and len([a for a in args if not a.startswith("-")]) == 1:
            return Decision("auto", "list of branches", "read")
        if sub == "tag" and len([a for a in args if not a.startswith("-")]) == 1 and "-d" not in args:
            return Decision("auto", "list of tags", "read")
        if sub == "stash" and (len(args) == 1 or args[1] in {"list", "show"}):
            return Decision("auto" if len(args) > 1 else "ask", "stash query" if len(args) > 1 else "git stash modifies the working tree",
                            "read" if len(args) > 1 else "git-destructive", destructive=len(args) == 1)
        if sub in GIT_READ:
            return Decision("auto", f"git {sub} (read)", "read")
        if sub in GIT_DESTRUCTIVE or (sub == "branch" and any(a in {"-D", "-d", "--delete", "-f", "--force"} for a in args)):
            return Decision("ask", f"⚠ DESTRUCTIVE: git {sub} can lose unsaved work", "git-destructive",
                            destructive=True)
        if sub in GIT_WRITE:
            return Decision("ask", f"git {sub} modifies the repository", "git")
        return Decision("ask", f"unlisted git subcommand: {sub or '(none)'}", "git")

    if prog in NETWORK:
        return Decision("ask", f"\"{prog}\" downloads or accesses the network", "network", network=True)
    if prog in INSTALL and sub in INSTALL[prog]:
        return Decision("ask", f"installing / updating dependencies: {prog} {sub} (network)", "dependencies", network=True)
    if prog in MODIFIES:
        destructive = prog in {"rm", "rmdir", "truncate"} or (prog == "mv" and "-f" in args)
        return Decision("ask", f"\"{prog}\" modifies files outside the diff workflow", "modify",
                        destructive=destructive)
    if prog == "sed" and any(a.startswith("-i") for a in args):
        return Decision("ask", "sed -i modifies files without a diff", "modify")
    if prog == "find":
        if any(a in {"-exec", "-execdir", "-ok", "-okdir", "-delete", "-fprint", "-fprintf", "-fls"} for a in args):
            return Decision("ask", "find with an action (execution or deletion)", "modify", destructive="-delete" in args)
        return Decision("auto", "file search", "read")
    if prog in {"sed", "awk"}:
        return Decision("auto", f"{prog} read-only", "read")
    for p, flag in FORMATTERS_WRITING:
        if prog == p and (not flag or flag in args or sub == flag):
            return Decision("ask", f"{prog} {flag} reformats source files without a prior diff", "modify")
    if prog in INLINE_FLAGS and any(a in INLINE_FLAGS[prog] for a in args[:3]):
        return Decision("ask", f"inline code ({prog} {next(a for a in args if a in INLINE_FLAGS[prog])}) generated by the model",
                        "code-inline")
    if prog in READ_ONLY:
        return Decision("auto", "read command", "read")
    if prog in RUNNERS:
        return Decision("auto", "compiling / testing / running the project in the sandbox", "build-test")
    if argv[0].startswith("./") or argv[0].startswith("target/") or "/" in argv[0]:
        real = Path(os.path.realpath(cwd / argv[0]))
        if real == ws.root or ws.root in real.parents:
            return Decision("auto", "running a workspace binary or script in the sandbox", "build-test")
        return Decision("deny", "executable outside the workspace", "outside-workspace")
    return Decision("ask", f"unlisted program: {prog}", "unknown")
