"""Versions de l'environnement et échantillonnage mémoire pendant un benchmark (lecture seule)."""
from __future__ import annotations

import platform
import re
import shutil
import subprocess
import threading
import time
from typing import Any

from ..config import ROOT


def _run(cmd: list[str], timeout: float = 10) -> str | None:
    if not shutil.which(cmd[0]):
        return None
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return (r.stdout or r.stderr).strip().splitlines()[0] if (r.stdout or r.stderr).strip() else None
    except Exception:  # noqa: BLE001
        return None


def versions() -> dict[str, Any]:
    dirty = _run(["git", "-C", str(ROOT), "status", "--porcelain"])
    return {
        "os": f"{platform.system()} {platform.mac_ver()[0] or platform.release()} {platform.machine()}",
        "python": platform.python_version(),
        "node": _run(["node", "--version"]),
        "php": _run(["php", "-v"]),
        "luau": _run(["brew", "list", "--versions", "luau"]),
        "git_commit": _run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"]),
        "git_dirty": bool(dirty),
    }


def _memory_snapshot() -> dict[str, float]:
    """Mémoire système (Go) via vm_stat + swap via sysctl. macOS uniquement."""
    out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=5).stdout
    page = int(re.search(r"page size of (\d+)", out).group(1)) if "page size" in out else 16384  # type: ignore[union-attr]

    def pages(label: str) -> int:
        m = re.search(rf"{label}:\s+(\d+)", out)
        return int(m.group(1)) if m else 0

    gb = page / 1e9
    swap = subprocess.run(["sysctl", "-n", "vm.swapusage"], capture_output=True, text=True, timeout=5).stdout
    m = re.search(r"used = ([\d.]+)M", swap)
    rss = 0
    ps = subprocess.run(["ps", "-axo", "rss=,comm="], capture_output=True, text=True, timeout=5).stdout
    for line in ps.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and re.search(r"LM Studio|lmstudio|llmworker", parts[1], re.IGNORECASE):
            rss += int(parts[0])
    return {
        "free_gb": round(pages("Pages free") * gb, 2),
        "used_gb": round((pages("Pages active") + pages("Pages wired down") + pages("Pages occupied by compressor")) * gb, 2),
        "compressed_gb": round(pages("Pages occupied by compressor") * gb, 2),
        "swap_used_gb": round(float(m.group(1)) / 1024, 2) if m else 0.0,
        "lmstudio_rss_gb": round(rss / 1e6, 2),
    }


class MemorySampler:
    """Échantillonne la mémoire toutes les `interval_s` secondes dans un thread de fond."""

    def __init__(self, interval_s: float = 3.0) -> None:
        self.interval_s = interval_s
        self.samples: list[dict[str, float]] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.samples.append(_memory_snapshot())
            except Exception:  # noqa: BLE001
                pass
            self._stop.wait(self.interval_s)

    def __enter__(self) -> "MemorySampler":
        if platform.system() == "Darwin":
            self._thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=10)

    def summary(self) -> dict[str, Any]:
        if not self.samples:
            return {"available": False}
        s = self.samples
        return {
            "available": True,
            "n_samples": len(s),
            "start": s[0],
            "end": s[-1],
            "peak_used_gb": max(x["used_gb"] for x in s),
            "min_free_gb": min(x["free_gb"] for x in s),
            "peak_swap_gb": max(x["swap_used_gb"] for x in s),
            "peak_lmstudio_rss_gb": max(x["lmstudio_rss_gb"] for x in s),
        }
