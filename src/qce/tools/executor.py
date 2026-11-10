"""Exécuteur de commandes isolé pour l'agent (étape 6).

- Jamais de shell : la commande est découpée (shlex) puis exécutée en argv ; `|`, `;`, `&&`, `>`… refusés.
- Dossier de travail fixe = racine du workspace (ou sous-dossier du workspace).
- macOS `sandbox-exec` : réseau coupé (sauf autorisation explicite), écriture limitée au workspace et à un
  dossier temporaire, lecture de `/Users` interdite sauf le workspace et les chaînes d'outils en lecture
  seule (~/.cargo, ~/.rustup) ; environnement minimal ; stdin fermé.
- Limites : durée murale, temps CPU, taille de fichier, sortie tronquée (début + fin), groupe tué au timeout.
- Fichiers du workspace modifiés par la commande détectés et sauvegardés avant exécution (annulables via
  le journal de l'étape 5), dans la limite d'une taille de workspace raisonnable.
"""
from __future__ import annotations

import os
import platform
import resource
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..permissions import SKIP_DIRS, Workspace
from ..permissions.checkpoints import CheckpointStore, sha256_bytes

HOME = Path.home()
TOOLCHAIN_READ = [HOME / ".cargo", HOME / ".rustup"]
SHELL_META = set("|&;<>`$(){}")
BUILD_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "target", "node_modules", "build",
              "dist", ".gradle", "out", "bin", "obj", ".next", ".cache", "coverage", ".coverage"}
MAX_OUTPUT = 6000
# Fichiers sensibles du workspace : illisibles même pour le code du projet exécuté (défense en profondeur).
SENSITIVE_REGEX = "".join(f' (regex #"{r}")' for r in (
    r"/\.env$", r"/\.env\.[^/]*$", r"/[^/]*\.env$", r"/\.envrc$", r"/\.netrc$", r"/\.npmrc$", r"/\.pypirc$",
    r"/\.git-credentials$", r"\.(pem|key|p12|pfx|keystore|jks|kdbx|tfstate|tfvars)$",
    r"/id_(rsa|dsa|ecdsa|ed25519)[^/]*$", r"/credentials(\.[^/]*)?$", r"/secrets\.[^/]*$",
    r"/\.(ssh|aws|gnupg|kube|docker)/",
))
SNAPSHOT_MAX_FILES = 3000
SNAPSHOT_MAX_FILE_BYTES = 1_000_000
SNAPSHOT_MAX_TOTAL = 30_000_000


class CommandError(Exception):
    """Commande invalide ou impossible à exécuter (renvoyée au modèle)."""


@dataclass
class CommandResult:
    argv: list[str]
    returncode: int | None
    stdout: str
    stderr: str
    timed_out: bool
    duration_s: float
    network: bool
    changed: list[str] = field(default_factory=list)      # fichiers source modifiés / créés / supprimés
    build_changed: int = 0                                 # fichiers modifiés dans des dossiers de build/cache
    undoable: bool = True

    def summary(self) -> str:
        status = "TIMEOUT" if self.timed_out else f"code de sortie {self.returncode}"
        lines = [f"$ {shlex.join(self.argv)}  → {status} ({self.duration_s:.1f} s)"]
        if self.stdout.strip():
            lines += ["--- stdout ---", self.stdout.rstrip()]
        if self.stderr.strip():
            lines += ["--- stderr ---", self.stderr.rstrip()]
        if self.changed:
            lines.append("⚠ fichiers modifiés par la commande : " + ", ".join(self.changed[:20])
                         + (" (annulables)" if self.undoable else " (NON annulables : workspace trop gros)"))
        if self.build_changed:
            lines.append(f"({self.build_changed} fichier(s) de build/cache modifiés)")
        return "\n".join(lines)


def parse_command(command: str) -> list[str]:
    """Découpe sans shell ; refuse les métacaractères de shell hors guillemets."""
    if not command.strip():
        raise CommandError("commande vide")
    if "\n" in command or "\0" in command:
        raise CommandError("une seule commande sur une ligne")
    try:
        lex = shlex.shlex(command, posix=True, punctuation_chars="|&;<>()")
        lex.whitespace_split = True
        tokens = list(lex)
    except ValueError as e:
        raise CommandError(f"commande mal formée : {e}") from None
    for t in tokens:
        if t and set(t) <= SHELL_META:
            raise CommandError(f"opérateur de shell interdit « {t} » : une seule commande, sans pipe ni redirection "
                               "(lance plusieurs appels si besoin)")
    if any("$(" in t or "`" in t for t in tokens):
        raise CommandError("substitution de commande interdite")
    return tokens


def _profile(ws: Path, tmp: Path, network: bool) -> str:
    reads = "".join(f' (subpath "{p}")' for p in TOOLCHAIN_READ if p.exists())
    # Métadonnées (lstat) des dossiers parents du workspace : nécessaires pour canonicaliser les chemins
    # (Node, Cargo…). Ni le contenu ni la liste des fichiers de ces dossiers ne deviennent lisibles.
    ancestors = "".join(f' (literal "{a}")' for a in ws.parents)
    return f"""(version 1)
(allow default)
{"" if network else "(deny network*)"}
(deny file-write*)
(allow file-write* (subpath "{ws}") (subpath "{tmp}") (literal "/dev/null") (literal "/dev/zero")
       (literal "/dev/tty") (literal "/dev/dtracehelper"))
(deny file-read* (subpath "/Users"))
(allow file-read* (subpath "{ws}") (subpath "{tmp}"){reads})
(allow file-read-metadata{ancestors})
(allow file-write* (regex #"^/private/var/folders/[^/]+/[^/]+/T/xcrun_db"))
(deny file-read* file-write*{SENSITIVE_REGEX})
(allow file-read* (regex #"/\\.env\\.(example|sample|template)$"))
"""


def _limits(cpu_s: int, fsize_mb: int) -> None:
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s))
    resource.setrlimit(resource.RLIMIT_FSIZE, (fsize_mb << 20, fsize_mb << 20))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def _clip(text: str) -> str:
    if len(text) <= MAX_OUTPUT:
        return text
    head, tail = text[: MAX_OUTPUT // 3], text[-(2 * MAX_OUTPUT) // 3:]
    return f"{head}\n… [{len(text) - len(head) - len(tail)} caractères omis] …\n{tail}"


def _is_build_path(rel: str) -> bool:
    return any(part in BUILD_DIRS for part in rel.split("/")[:-1])


class Snapshot:
    """Contenu des fichiers source du workspace avant une commande (pour détection et annulation)."""

    def __init__(self, ws: Workspace) -> None:
        self.ws = ws
        self.files: dict[str, tuple[int, int]] = {}   # rel -> (taille, mtime_ns)
        self.contents: dict[str, bytes] = {}
        self.complete = True
        total = 0
        for dirpath, dirnames, filenames in os.walk(ws.root, followlinks=False):
            dirnames[:] = [d for d in dirnames if d != ".git"]
            for name in filenames:
                p = Path(dirpath, name)
                if p.is_symlink():
                    continue
                rel = p.relative_to(ws.root).as_posix()
                st = p.stat()
                self.files[rel] = (st.st_size, st.st_mtime_ns)
                if _is_build_path(rel):
                    continue
                if len(self.contents) >= SNAPSHOT_MAX_FILES or st.st_size > SNAPSHOT_MAX_FILE_BYTES \
                        or total + st.st_size > SNAPSHOT_MAX_TOTAL:
                    self.complete = False
                    continue
                self.contents[rel] = p.read_bytes()
                total += st.st_size

    def diff(self) -> tuple[list[str], list[str], list[str]]:
        """(modifiés, créés, supprimés) par rapport à l'état actuel."""
        after = Snapshot.__new__(Snapshot)
        now: dict[str, tuple[int, int]] = {}
        for dirpath, dirnames, filenames in os.walk(self.ws.root, followlinks=False):
            dirnames[:] = [d for d in dirnames if d != ".git"]
            for name in filenames:
                p = Path(dirpath, name)
                if not p.is_symlink():
                    st = p.stat()
                    now[p.relative_to(self.ws.root).as_posix()] = (st.st_size, st.st_mtime_ns)
        del after
        modified = [r for r in now if r in self.files and now[r] != self.files[r]]
        created = [r for r in now if r not in self.files]
        deleted = [r for r in self.files if r not in now]
        return modified, created, deleted


class Executor:
    def __init__(self, ws: Workspace, store: CheckpointStore | None = None, timeout_s: float = 120.0,
                 cpu_s: int = 120, fsize_mb: int = 100) -> None:
        self.ws = ws
        self.store = store
        self.timeout_s = timeout_s
        self.cpu_s = cpu_s
        self.fsize_mb = fsize_mb
        self.isolated = platform.system() == "Darwin" and Path("/usr/bin/sandbox-exec").exists()

    def run(self, argv: list[str], cwd: str = ".", network: bool = False, timeout_s: float | None = None) -> CommandResult:
        if not self.isolated:
            raise CommandError("isolation indisponible (sandbox-exec absent) : exécution refusée")
        workdir = self.ws.resolve(cwd)
        if not workdir.is_dir():
            raise CommandError(f"dossier de travail introuvable : {cwd}")
        exe = shutil.which(argv[0], path=self._path())
        if exe is None and not (workdir / argv[0]).is_file():
            raise CommandError(f"programme introuvable : {argv[0]}")
        snap = Snapshot(self.ws)
        tmp = Path(tempfile.mkdtemp(prefix="qce-run-"))
        tmp_real = Path(os.path.realpath(tmp))
        try:
            prof = tmp_real / ".profile.sb"
            prof.write_text(_profile(self.ws.root, tmp_real, network))
            env = {
                "PATH": self._path(), "HOME": str(tmp_real), "TMPDIR": str(tmp_real), "LANG": "en_US.UTF-8",
                "LC_ALL": "en_US.UTF-8", "TERM": "dumb", "NO_COLOR": "1", "CI": "1",
                "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1",
                "RUSTUP_HOME": str(HOME / ".rustup"), "CARGO_HOME": str(HOME / ".cargo"),
                "CARGO_TARGET_DIR": str(self.ws.root / "target"), "CARGO_NET_OFFLINE": "false" if network else "true",
                "npm_config_cache": str(tmp_real / "npm"), "npm_config_offline": "false" if network else "true",
                "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
            }
            t0 = time.perf_counter()
            proc = subprocess.Popen(
                ["/usr/bin/sandbox-exec", "-f", str(prof), *argv], cwd=workdir, env=env, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
                preexec_fn=lambda: _limits(self.cpu_s, self.fsize_mb),  # noqa: PLW1509
            )
            timed_out = False
            try:
                out, err = proc.communicate(timeout=timeout_s or self.timeout_s)
            except subprocess.TimeoutExpired:
                timed_out = True
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                out, err = proc.communicate()
            dur = time.perf_counter() - t0
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        modified, created, deleted = snap.diff()
        src = [r for r in modified + created + deleted if not _is_build_path(r)]
        res = CommandResult(argv, None if timed_out else proc.returncode, _clip(out.decode("utf-8", "replace")),
                            _clip(err.decode("utf-8", "replace")), timed_out, dur, network,
                            changed=sorted(src), build_changed=len(modified + created + deleted) - len(src),
                            undoable=snap.complete)
        if self.store and src:
            self._record(snap, modified, created, deleted)
        return res

    def _record(self, snap: Snapshot, modified: list[str], created: list[str], deleted: list[str]) -> None:
        assert self.store is not None
        for rel in modified + deleted:
            if _is_build_path(rel) or rel not in snap.contents:
                continue
            p = self.ws.root / rel
            after = p.read_bytes() if p.is_file() else None
            op = "command-edit" if after is not None else "command-delete"
            self.store.record(op, p, snap.contents[rel], None, after)
        for rel in created:
            if _is_build_path(rel):
                continue
            p = self.ws.root / rel
            if p.is_file():
                self.store.record("command-create", p, None, None, p.read_bytes())

    @staticmethod
    def _path() -> str:
        return ":".join(["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", str(HOME / ".cargo" / "bin")])


def file_sha_or_none(p: Path) -> str | None:
    return sha256_bytes(p.read_bytes()) if p.is_file() else None
