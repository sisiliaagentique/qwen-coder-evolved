"""Exécution isolée de code généré (macOS `sandbox-exec`, repli sans isolation réseau ailleurs).

Garanties sur macOS (testées) :
- réseau interdit (y compris 127.0.0.1, donc pas d'accès à LM Studio) ;
- lecture de `/Users` interdite (secrets, clés SSH, projets) ;
- écriture limitée au dossier de travail temporaire ;
- environnement minimal (pas de variables héritées), stdin fermé ;
- temps CPU, taille de fichier et durée murale limités ; groupe de processus tué au timeout.

Limite connue : la mémoire n'est pas plafonnée (RLIMIT_AS n'est pas fiable sous macOS).
"""
from __future__ import annotations

import os
import platform
import resource
import shutil
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

MAX_OUTPUT = 20_000
SAFE_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"


@dataclass(frozen=True)
class SandboxResult:
    returncode: int | None
    stdout: str
    stderr: str
    timed_out: bool
    duration_s: float
    isolated: bool


def sandbox_available() -> bool:
    return platform.system() == "Darwin" and Path("/usr/bin/sandbox-exec").exists()


def _profile(workdir: Path) -> str:
    wd = str(workdir.resolve())
    return f"""(version 1)
(allow default)
(deny network*)
(deny file-write*)
(allow file-write* (subpath "{wd}") (literal "/dev/null") (literal "/dev/zero"))
(deny file-read* (subpath "/Users"))
"""


def _limits(cpu_s: int, fsize_mb: int) -> None:
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s))
    fsize = fsize_mb * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_FSIZE, (fsize, fsize))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def run_in_sandbox(
    cmd: list[str],
    files: dict[str, str],
    timeout_s: float = 10.0,
    cpu_s: int = 10,
    fsize_mb: int = 5,
    require_isolation: bool = True,
) -> SandboxResult:
    """Écrit `files` dans un dossier temporaire, y exécute `cmd`, puis supprime le dossier."""
    isolated = sandbox_available()
    if require_isolation and not isolated:
        raise RuntimeError("isolation indisponible (sandbox-exec absent) : exécution refusée")
    workdir = Path(tempfile.mkdtemp(prefix="qce-sbx-"))
    try:
        for name, content in files.items():
            target = (workdir / name).resolve()
            if workdir.resolve() not in target.parents:
                raise ValueError(f"nom de fichier hors sandbox : {name}")
            target.write_text(content, encoding="utf-8")
        argv = list(cmd)
        if isolated:
            prof = workdir / ".profile.sb"
            prof.write_text(_profile(workdir))
            argv = ["/usr/bin/sandbox-exec", "-f", str(prof), *argv]
        env = {"PATH": SAFE_PATH, "HOME": str(workdir), "TMPDIR": str(workdir), "LANG": "en_US.UTF-8",
               "PYTHONDONTWRITEBYTECODE": "1", "NO_COLOR": "1"}
        t0 = time.perf_counter()
        proc = subprocess.Popen(
            argv, cwd=workdir, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, start_new_session=True,
            preexec_fn=lambda: _limits(cpu_s, fsize_mb),  # noqa: PLW1509 - fork/exec simple, pas de threads côté enfant
        )
        timed_out = False
        try:
            out, err = proc.communicate(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            out, err = proc.communicate()
        return SandboxResult(
            returncode=None if timed_out else proc.returncode,
            stdout=out.decode("utf-8", "replace")[-MAX_OUTPUT:],
            stderr=err.decode("utf-8", "replace")[-MAX_OUTPUT:],
            timed_out=timed_out,
            duration_s=time.perf_counter() - t0,
            isolated=isolated,
        )
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
