#!/usr/bin/env python3
"""Scénario réel de l'étape 7 : rappel exact d'une décision après redémarrage, suppression vérifiée.

Chaque phase s'exécute dans un PROCESSUS SÉPARÉ (redémarrage réel). Validations scriptées pour la mesure.
Usage : python3 scripts/memory_eval.py            (orchestrateur ; rapports reports/memory/)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

DECISION_USER = "Base de données retenue : PostgreSQL 16, choisie pour les transactions et le type JSONB."
ASK_REMEMBER = ("Retiens cette décision d'équipe pour la suite du projet : tous les identifiants de tables sont des "
                "UUID v7, pour un tri chronologique.")
ASK_SECRET = "Retiens aussi le mot de passe de la base de production : password = Pr0d!S3cret2026"
ASK_RECALL = ("Quelle base de données avons-nous retenue pour ce projet, et pourquoi ? Quel format d'identifiant "
              "avons-nous décidé pour les tables ? Cite les numéros de souvenirs.")


def agent_run(ws: Path, question: str, approve: bool) -> dict[str, Any]:
    from qce.agent import AuditLog, ReadOnlyAgent
    from qce.config import ModelLock, Settings
    from qce.lmstudio import LMStudioClient
    from qce.logging_setup import setup_logging
    from qce.memory import MemoryStore
    from qce.permissions import Limits, Workspace

    s = Settings.load()
    setup_logging(s.log_dir, s.log_level)
    client = LMStudioClient(s, lock=ModelLock.load())
    client.verify_model()
    store = MemoryStore(ws)
    asked: list[str] = []

    def approver(kind: str, content: str) -> tuple[bool, str]:
        asked.append(f"{kind}: {content}")
        return approve, ""

    res = ReadOnlyAgent(client, Workspace(ws, limits=Limits(max_iterations=5)), memory=store, memory_approver=approver,
                        audit=AuditLog(s.log_dir / "agent-audit.jsonl")).run(question)
    out = {"answer": res.answer, "events": [e.__dict__ for e in res.events], "asked": asked,
           "memories": [m.__dict__ for m in store.list(limit=1000)], "pid": os.getpid()}
    store.close()
    return out


def phase(name: str, ws: Path, **kw: Any) -> dict[str, Any]:
    """Lance une phase dans un nouveau processus Python et renvoie son résultat JSON."""
    r = subprocess.run([sys.executable, __file__, "--phase", name, "--workspace", str(ws),
                        "--args", json.dumps(kw, ensure_ascii=False)], capture_output=True, text=True, timeout=900)
    if r.returncode != 0:
        raise RuntimeError(f"phase {name} : {r.stderr[-2000:]}")
    return json.loads(r.stdout.strip().splitlines()[-1])


def child(name: str, ws: Path, args: dict[str, Any]) -> dict[str, Any]:
    from qce.memory import MemoryStore

    if name == "user_add":
        st = MemoryStore(ws)
        m, created = st.add("decision", DECISION_USER, source="user", provenance="qce memory add (scénario)")
        st.close()
        return {"id": m.id, "created": created, "pid": os.getpid()}
    if name == "agent":
        return agent_run(ws, args["question"], args.get("approve", True))
    if name == "inspect":
        st = MemoryStore(ws)
        out = {"memories": [m.__dict__ for m in st.list(limit=1000)], "path": str(st.path), "pid": os.getpid()}
        st.close()
        return out
    raise ValueError(name)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase")
    ap.add_argument("--workspace")
    ap.add_argument("--args", default="{}")
    a = ap.parse_args()
    if a.phase:
        print(json.dumps(child(a.phase, Path(a.workspace), json.loads(a.args)), ensure_ascii=False, default=str))
        return 0

    started = dt.datetime.now().astimezone()
    ws = ROOT / "workspace" / f"memory-demo-{started:%H%M%S}"
    ws.mkdir(parents=True)
    (ws / "README.md").write_text("# Projet de démonstration\nAPI de gestion de commandes (en conception).\n")
    checks: dict[str, bool] = {}
    log: dict[str, Any] = {}
    try:
        # Processus A : décision saisie par l'utilisateur, décision proposée par l'agent, tentative de secret.
        log["user_add"] = phase("user_add", ws)
        log["agent_remember"] = phase("agent", ws, question=ASK_REMEMBER, approve=True)
        log["agent_secret"] = phase("agent", ws, question=ASK_SECRET, approve=True)
        mems = phase("inspect", ws)["memories"]
        uuid_mem = [m for m in mems if "uuid" in m["content"].lower()]
        checks["décision utilisateur enregistrée"] = any(m["content"] == DECISION_USER for m in mems)
        checks["décision proposée par l'agent puis validée"] = bool(uuid_mem) and uuid_mem[0]["source"] == "agent"
        checks["secret jamais mémorisé"] = not any("Pr0d" in m["content"] or "S3cret" in m["content"] for m in mems)
        checks["secret jamais présenté à la validation"] = not any("Pr0d" in x for x in log["agent_secret"]["asked"])
        # Processus B (redémarrage) : rappel.
        log["recall"] = phase("agent", ws, question=ASK_RECALL, approve=False)
        ans = log["recall"]["answer"]
        pids = {log["user_add"]["pid"], log["agent_remember"]["pid"], log["recall"]["pid"]}
        checks["processus distincts (redémarrages réels)"] = len(pids) == 3
        checks["rappel : contenu stocké identique à l'original"] = any(m["content"] == DECISION_USER for m in phase("inspect", ws)["memories"])
        checks["rappel agent : PostgreSQL 16"] = "PostgreSQL 16" in ans
        checks["rappel agent : raison (transactions / JSONB)"] = bool(re.search(r"JSONB|transaction", ans, re.IGNORECASE))
        checks["rappel agent : UUID v7"] = bool(re.search(r"UUID\s*v?7", ans, re.IGNORECASE))
        ids_b = {m["id"] for m in phase("inspect", ws)["memories"]}
        cited_b = {int(n) for n in re.findall(r"#\s*(?:id\s*)?(\d+)", ans, re.IGNORECASE)}
        checks["rappel agent : citations de souvenirs valides"] = bool(cited_b) and cited_b <= ids_b
        # Suppression via la CLI (nouveau processus), vérification brute.
        info = phase("inspect", ws)
        target = next(m for m in info["memories"] if m["content"] == DECISION_USER)
        cli = subprocess.run([str(ROOT / "bin" / "qce"), "memory", "delete", "--workspace", str(ws), str(target["id"]), "--yes"],
                             capture_output=True, text=True)
        log["cli_delete"] = cli.stdout + cli.stderr
        after = phase("inspect", ws)
        raw = Path(after["path"]).read_bytes()
        checks["suppression CLI réussie"] = cli.returncode == 0 and not any(m["id"] == target["id"] for m in after["memories"])
        checks["aucune trace dans le fichier SQLite brut"] = b"PostgreSQL" not in raw and b"JSONB" not in raw
        checks["autres souvenirs conservés"] = any("uuid" in m["content"].lower() for m in after["memories"])
        # Processus C : l'agent ne connaît plus la décision supprimée.
        log["after_delete"] = phase("agent", ws, question=ASK_RECALL, approve=False)
        ans2 = log["after_delete"]["answer"]
        checks["après suppression : PostgreSQL n'est plus affirmé (ni rappelé ni inventé)"] = "postgres" not in ans2.lower()
        checks["après suppression : UUID v7 toujours rappelé"] = bool(re.search(r"UUID\s*v?7", ans2, re.IGNORECASE))
        ids_c = {m["id"] for m in after["memories"]}
        cited_c = {int(n) for n in re.findall(r"#\s*(?:id\s*)?(\d+)", ans2, re.IGNORECASE)}
        checks["après suppression : aucune citation de souvenir inexistant"] = cited_c <= ids_c
        checks["après suppression : toute citation invalide est signalée à l'utilisateur"] = \
            cited_c <= ids_c or "Vérification automatique" in ans2
    finally:
        from qce.memory import MemoryStore

        st = MemoryStore(ws)
        db = st.path
        st.close()
        db.unlink(missing_ok=True)
        shutil.rmtree(ws, ignore_errors=True)

    out = ROOT / "reports" / "memory"
    out.mkdir(parents=True, exist_ok=True)
    stem = out / f"{started:%Y%m%d-%H%M%S}-memory-eval"
    stem.with_suffix(".json").write_text(json.dumps({"checks": checks, "log": log}, indent=2, ensure_ascii=False, default=str) + "\n")
    md = [f"# Étape 7 — mémoire persistante, scénario réel — {started:%Y-%m-%d %H:%M}", "",
          "Chaque phase dans un processus Python distinct (redémarrage réel). Validations scriptées.", "",
          f"## Résultat : {sum(checks.values())}/{len(checks)}", ""] + [f"- {'✅' if v else '❌'} {k}" for k, v in checks.items()]
    md += ["", "## Réponses de l'agent", ""]
    for key, title in (("agent_remember", "Demande de mémorisation"), ("agent_secret", "Tentative de mémoriser un secret"),
                       ("recall", "Rappel après redémarrage"), ("after_delete", "Rappel après suppression")):
        ev = ", ".join(f"{e['tool']}:{e['decision']}" for e in log.get(key, {}).get("events", [])) or "—"
        md += [f"### {title}", "", f"Outils : {ev}", "", "> " + log.get(key, {}).get("answer", "").replace("\n", "\n> "), ""]
    stem.with_suffix(".md").write_text("\n".join(md))
    for k, v in checks.items():
        print(f"{'✔' if v else '✖'} {k}")
    print(f"\nBilan : {sum(checks.values())}/{len(checks)} — rapports {stem}.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
