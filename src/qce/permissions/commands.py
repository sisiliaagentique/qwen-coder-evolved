"""Politique des commandes de l'agent : auto (bac à sable), à valider, ou refusée.

Principe : liste blanche plutôt que shell libre. Toute commande est exécutée SANS shell dans le bac à sable
(étape 6). Le niveau décide seulement si une validation humaine est nécessaire avant l'exécution.

- auto  : lecture, compilation, tests, exécution du code du projet — confiné (pas de réseau, écriture limitée
          au workspace, fichiers source sauvegardés et annulables).
- ask   : code inline (-c / -e), commandes qui modifient des fichiers, installation de dépendances, réseau,
          Git en écriture ou destructif, programme inconnu, chemin hors workspace.
- deny  : élévation de privilèges, installation système, trousseau, publication, wrappers qui masquent une
          autre commande, fichiers sensibles.
Agnostique du langage : aucune chaîne d'outils n'est privilégiée.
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
    category: str       # lecture | build-test | modification | dépendances | réseau | git | git-destructif | …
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
# Exécutent le code du projet : auto en bac à sable, sauf code inline.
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
# Sous-commandes de gestionnaires de paquets qui téléchargent / installent.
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
    """Argument ressemblant à un chemin qui sort du workspace (absolu, ~ ou ..)."""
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
        return Decision("deny", f"« {prog} » est interdit à l'agent (privilèges, système, réseau brut ou wrapper)", "interdit")
    if any(_sensitive(a) for a in args if not a.startswith("-")) and not ws.allow_sensitive:
        return Decision("deny", "argument désignant un fichier sensible (.env, clé…)", "sensible")
    if prog in PUBLISH and sub in PUBLISH[prog]:
        return Decision("deny", f"« {prog} {sub} » publie ou s'authentifie auprès d'un registre", "publication")
    if prog in {"pip", "pip3"} or (prog in {"python", "python3"} and args[:2] == ["-m", "pip"]):
        verb = args[2] if prog.startswith("python") and len(args) > 2 else sub
        if verb in INSTALL["pip"]:
            return Decision("ask", "installation de paquets Python (réseau)", "dépendances", network=True)
        return Decision("auto", "consultation pip", "lecture")
    outside = [a for a in args if _outside(ws, cwd, a)]
    writes = prog in MODIFIES or (prog == "sed" and any(a.startswith("-i") for a in args)) or prog in {"tee", "dd"}
    if outside and writes:
        return Decision("deny", f"écriture hors du dossier de travail ({outside[0]}) : ouvre ce dossier comme dossier de "
                        "travail pour y agir (autorisation explicite) ; le bac à sable bloque toute écriture ailleurs",
                        "hors-workspace")
    if outside and prog not in {"echo", "printf"}:
        return Decision("ask", f"chemin hors du workspace : {outside[0]}", "hors-workspace")

    if prog == "git":
        if any(a == "-c" or a.startswith("--exec-path") or a.startswith("--git-dir") for a in args):
            return Decision("deny", "options git -c / --git-dir / --exec-path interdites", "git")
        if sub in GIT_NETWORK:
            return Decision("ask", f"git {sub} accède au réseau", "réseau", network=True)
        if sub == "config" and ("--global" in args or "--system" in args):
            return Decision("deny", "configuration git globale interdite", "git")
        if sub == "branch" and not any(a in {"-d", "-D", "-m", "-M", "--delete", "--move", "-f", "--force"} for a in args) \
                and len([a for a in args if not a.startswith("-")]) == 1:
            return Decision("auto", "liste des branches", "lecture")
        if sub == "tag" and len([a for a in args if not a.startswith("-")]) == 1 and "-d" not in args:
            return Decision("auto", "liste des tags", "lecture")
        if sub == "stash" and (len(args) == 1 or args[1] in {"list", "show"}):
            return Decision("auto" if len(args) > 1 else "ask", "consultation du stash" if len(args) > 1 else "git stash modifie l'arbre de travail",
                            "lecture" if len(args) > 1 else "git-destructif", destructive=len(args) == 1)
        if sub in GIT_READ:
            return Decision("auto", f"git {sub} (lecture)", "lecture")
        if sub in GIT_DESTRUCTIVE or (sub == "branch" and any(a in {"-D", "-d", "--delete", "-f", "--force"} for a in args)):
            return Decision("ask", f"⚠ DESTRUCTIF : git {sub} peut perdre du travail non sauvegardé", "git-destructif",
                            destructive=True)
        if sub in GIT_WRITE:
            return Decision("ask", f"git {sub} modifie le dépôt", "git")
        return Decision("ask", f"sous-commande git non répertoriée : {sub or '(aucune)'}", "git")

    if prog in NETWORK:
        return Decision("ask", f"« {prog} » télécharge ou accède au réseau", "réseau", network=True)
    if prog in INSTALL and sub in INSTALL[prog]:
        return Decision("ask", f"installation / mise à jour de dépendances : {prog} {sub} (réseau)", "dépendances", network=True)
    if prog in MODIFIES:
        destructive = prog in {"rm", "rmdir", "truncate"} or (prog == "mv" and "-f" in args)
        return Decision("ask", f"« {prog} » modifie des fichiers hors du circuit des diffs", "modification",
                        destructive=destructive)
    if prog == "sed" and any(a.startswith("-i") for a in args):
        return Decision("ask", "sed -i modifie des fichiers sans diff", "modification")
    if prog == "find":
        if any(a in {"-exec", "-execdir", "-ok", "-okdir", "-delete", "-fprint", "-fprintf", "-fls"} for a in args):
            return Decision("ask", "find avec action (exécution ou suppression)", "modification", destructive="-delete" in args)
        return Decision("auto", "recherche de fichiers", "lecture")
    if prog in {"sed", "awk"}:
        return Decision("auto", f"{prog} en lecture", "lecture")
    for p, flag in FORMATTERS_WRITING:
        if prog == p and (not flag or flag in args or sub == flag):
            return Decision("ask", f"{prog} {flag} reformate des fichiers source sans diff préalable", "modification")
    if prog in INLINE_FLAGS and any(a in INLINE_FLAGS[prog] for a in args[:3]):
        return Decision("ask", f"code inline ({prog} {next(a for a in args if a in INLINE_FLAGS[prog])}) généré par le modèle",
                        "code-inline")
    if prog in READ_ONLY:
        return Decision("auto", "commande de lecture", "lecture")
    if prog in RUNNERS:
        return Decision("auto", "compilation / tests / exécution du projet en bac à sable", "build-test")
    if argv[0].startswith("./") or argv[0].startswith("target/") or "/" in argv[0]:
        real = Path(os.path.realpath(cwd / argv[0]))
        if real == ws.root or ws.root in real.parents:
            return Decision("auto", "exécution d'un binaire ou script du workspace en bac à sable", "build-test")
        return Decision("deny", "exécutable hors du workspace", "hors-workspace")
    return Decision("ask", f"programme non répertorié : {prog}", "inconnu")
