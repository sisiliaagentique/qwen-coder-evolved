"""Isolated execution of generated code (macOS `sandbox-exec`, fallback without network isolation elsewhere).

Guarantees on macOS (tested):
- network forbidden (including 127.0.0.1, so no access to LM Studio);
- reading `/Users` forbidden (secrets, SSH keys, projects);
- writes limited to the temporary working folder;
- minimal environment (no inherited variables), stdin closed;
- limited CPU time, file size and wall-clock time; process group killed on timeout.

Known limitation: memory is not capped (RLIMIT_AS is unreliable on macOS).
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


def _profile(workdir: Path, extra_read: tuple[Path, ...] = ()) -> str:
    wd = str(workdir.resolve())
    # Read-only exceptions under /Users, for toolchains installed there (e.g. ~/.rustup/toolchains); later rules win.
    allow = "".join(f'(allow file-read* (subpath "{p.resolve()}"))\n' for p in extra_read)
    return f"""(version 1)
(allow default)
(deny network*)
(deny file-write*)
(allow file-write* (subpath "{wd}") (literal "/dev/null") (literal "/dev/zero"))
(deny file-read* (subpath "/Users"))
{allow}"""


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
    extra_read: tuple[Path, ...] = (),
) -> SandboxResult:
    """Writes `files` to a temporary folder, runs `cmd` there, then deletes the folder.

    `extra_read`: folders that stay readable despite the /Users ban (toolchains only, never a project or home).
    """
    for p in extra_read:
        if p.resolve() == Path.home().resolve() or Path.home().resolve() not in p.resolve().parents:
            raise ValueError(f"extra_read must be a folder inside the home directory, not the home itself: {p}")
    isolated = sandbox_available()
    if require_isolation and not isolated:
        raise RuntimeError("isolation unavailable (sandbox-exec missing): execution refused")
    workdir = Path(tempfile.mkdtemp(prefix="qce-sbx-"))
    try:
        for name, content in files.items():
            target = (workdir / name).resolve()
            if workdir.resolve() not in target.parents:
                raise ValueError(f"file name outside the sandbox: {name}")
            target.write_text(content, encoding="utf-8")
        argv = list(cmd)
        if isolated:
            prof = workdir / ".profile.sb"
            prof.write_text(_profile(workdir, extra_read))
            argv = ["/usr/bin/sandbox-exec", "-f", str(prof), *argv]
        env = {"PATH": SAFE_PATH, "HOME": str(workdir), "TMPDIR": str(workdir), "LANG": "en_US.UTF-8",
               "PYTHONDONTWRITEBYTECODE": "1", "NO_COLOR": "1"}
        t0 = time.perf_counter()
        proc = subprocess.Popen(
            argv, cwd=workdir, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, start_new_session=True,
            preexec_fn=lambda: _limits(cpu_s, fsize_mb),  # noqa: PLW1509 - simple fork/exec, no threads in the child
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
