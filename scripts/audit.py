#!/usr/bin/env python3
"""Audit reproductible de l'environnement Qwen Coder Evolved (étape 0).

Lecture seule : aucune commande n'écrit hors de reports/audit/, aucun réglage
LM Studio n'est modifié, aucun accès réseau hors 127.0.0.1.

Usage (depuis la racine du dépôt) :
    python3 scripts/audit.py            # audit complet + sonde API locale
    python3 scripts/audit.py --no-api   # sans interroger LM Studio
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCK = ROOT / "config" / "model.lock.json"
OUT_DIR = ROOT / "reports" / "audit"
API = os.environ.get("LMSTUDIO_BASE_URL", "http://127.0.0.1:1234")


def run(cmd: list[str], timeout: int = 20) -> str | None:
    """Exécute une commande en lecture seule ; renvoie stdout ou None."""
    if not shutil.which(cmd[0]) and not Path(cmd[0]).exists():
        return None
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return (r.stdout or r.stderr).strip() or None
    except Exception as exc:  # noqa: BLE001 - audit tolérant
        return f"ERROR: {exc}"


def sysctl(key: str) -> str | None:
    return run(["sysctl", "-n", key])


def http(method: str, path: str, body: dict | None = None, timeout: int = 120) -> dict:
    url = API.rstrip("/") + path
    if not url.startswith(("http://127.0.0.1", "http://localhost")):
        return {"error": "refus : seul localhost est autorisé à l'étape 0"}
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    t0 = dt.datetime.now()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            payload = json.loads(r.read().decode() or "{}")
            return {"status": r.status, "latency_s": (dt.datetime.now() - t0).total_seconds(),
                    "json": payload}
    except urllib.error.HTTPError as e:
        return {"status": e.code, "error": e.read().decode()[:500]}
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(8 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def audit_system() -> dict:
    home = Path.home()
    du = shutil.disk_usage(home)
    return {
        "os": {"product": run(["sw_vers", "-productName"]),
               "version": run(["sw_vers", "-productVersion"]),
               "build": run(["sw_vers", "-buildVersion"]),
               "platform": platform.platform(), "arch": platform.machine()},
        "cpu": {"brand": sysctl("machdep.cpu.brand_string"),
                "cores_total": sysctl("hw.ncpu"),
                "cores_perf": sysctl("hw.perflevel0.physicalcpu"),
                "cores_eff": sysctl("hw.perflevel1.physicalcpu")},
        "gpu": run(["system_profiler", "SPDisplaysDataType", "-detailLevel", "mini"], 40),
        "memory": {"total_bytes": sysctl("hw.memsize"),
                   "pressure": run(["memory_pressure", "-Q"]),
                   "swap": sysctl("vm.swapusage")},
        "disk_home": {"total_gb": round(du.total / 1e9, 1), "free_gb": round(du.free / 1e9, 1)},
        "tools": {name: run(cmd) for name, cmd in {
            "python3": ["python3", "--version"],
            "pip3": ["pip3", "--version"],
            "uv": ["uv", "--version"],
            "conda": ["conda", "--version"],
            "node": ["node", "--version"],
            "npm": ["npm", "--version"],
            "git": ["git", "--version"],
            "brew": ["brew", "--version"],
            "docker": ["docker", "--version"],
            "lms": [str(home / ".lmstudio/bin/lms"), "version"],
        }.items()},
        "python_runtime": sys.version,
    }


def audit_model(skip_hash: bool) -> dict:
    lock = json.loads(LOCK.read_text())
    path = Path(os.path.expanduser(lock["gguf_path"]))
    res = {"expected": lock, "exists": path.exists()}
    if path.exists():
        res["size_bytes"] = path.stat().st_size
        if not skip_hash:
            res["sha256"] = sha256(path)
            res["intact"] = res["sha256"] == lock["sha256"]
    return res


def audit_api() -> dict:
    out = {"base_url": API}
    out["openai_models"] = http("GET", "/v1/models", timeout=10)
    out["lmstudio_models"] = http("GET", "/api/v1/models", timeout=10)
    model = os.environ.get("LMSTUDIO_MODEL", "qwen2.5-coder-7b-instruct-abliterated")
    # Échange minimal (sonde de connectivité, pas un benchmark).
    out["chat_probe"] = http("POST", "/v1/chat/completions", {
        "model": model, "temperature": 0, "max_tokens": 16,
        "messages": [{"role": "user", "content": "Réponds uniquement: OK"}]})
    # Sonde tool calling : le serveur renvoie-t-il des tool_calls structurés ?
    out["tool_probe"] = http("POST", "/v1/chat/completions", {
        "model": model, "temperature": 0, "max_tokens": 128,
        "messages": [{"role": "user", "content": "Quelle heure est-il à Paris ? Utilise l'outil."}],
        "tools": [{"type": "function", "function": {
            "name": "get_time", "description": "Heure actuelle d'une ville",
            "parameters": {"type": "object", "properties": {"city": {"type": "string"}},
                           "required": ["city"]}}}]})
    # Endpoint compatible Anthropic : simple détection de présence.
    out["anthropic_messages"] = http("POST", "/v1/messages", {
        "model": model, "max_tokens": 8,
        "messages": [{"role": "user", "content": "OK"}]}, timeout=60)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-api", action="store_true")
    ap.add_argument("--no-hash", action="store_true")
    a = ap.parse_args()
    report = {"generated_at": dt.datetime.now().astimezone().isoformat(),
              "system": audit_system(), "model": audit_model(a.no_hash)}
    if not a.no_api:
        report["api"] = audit_api()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"audit-{dt.datetime.now():%Y%m%d-%H%M%S}.json"
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False))
    m = report["model"]
    print(f"Rapport : {out}")
    print(f"Modèle intact : {m.get('intact', 'non vérifié')}")
    if "api" in report:
        print(f"API /v1/models : {report['api']['openai_models'].get('status', report['api']['openai_models'].get('error'))}")
    return 0 if m.get("intact", True) else 2


if __name__ == "__main__":
    raise SystemExit(main())
