#!/usr/bin/env python3
"""Scénario réel de l'étape 6 : l'agent corrige des bugs dans 4 projets (Python, JavaScript, C, Rust).

Pour chaque démo de examples/bugfix/ : copie dans workspace/, `run_fix` contre LM Studio, puis retour arrière.
Validations scriptées pour la mesure : écritures validées (diffs enregistrés), commandes « à valider » REFUSÉES
(utilisateur prudent). Vérifie : tests verts, fichiers de test intacts, reste du dépôt intact, rollback exact.

Usage : python3 scripts/fix_eval.py [--only python-pagination ...] [--max-cycles 3]
Rapports : reports/fix/<date>-fix-eval.{json,md}
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import shlex
import shutil
import sys
import tomllib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from qce.agent import DEFAULT_PROTECTED, AuditLog, run_fix  # noqa: E402
from qce.config import ModelLock, Settings  # noqa: E402
from qce.lmstudio import LMStudioClient  # noqa: E402
from qce.logging_setup import setup_logging  # noqa: E402
from qce.permissions import Limits, Workspace  # noqa: E402
from qce.permissions.checkpoints import CheckpointStore  # noqa: E402
from qce.tools.executor import BUILD_DIRS  # noqa: E402

DEMOS = ROOT / "examples" / "bugfix"


def source_state(root: Path) -> dict[str, str]:
    out = {}
    for dirpath, dirnames, files in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in BUILD_DIRS and d != ".git"]
        for f in files:
            p = Path(dirpath, f)
            if f == "Cargo.lock":
                continue  # généré par cargo à la compilation
            out[p.relative_to(root).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def repo_state() -> dict[str, str]:
    skip = {".git", "workspace", "logs", "data", "reports", "__pycache__"}
    out = {}
    for dirpath, dirnames, files in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in skip]
        for f in files:
            p = Path(dirpath, f)
            out[str(p)] = str(p.stat().st_mtime_ns)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--max-cycles", type=int, default=3)
    a = ap.parse_args()
    s = Settings.load()
    setup_logging(s.log_dir, s.log_level)
    client = LMStudioClient(s, lock=ModelLock.load())
    info = client.verify_model()
    audit = AuditLog(s.log_dir / "agent-audit.jsonl")
    started = dt.datetime.now().astimezone()
    repo_before = repo_state()
    rows: list[dict[str, Any]] = []

    for demo in sorted(p for p in DEMOS.iterdir() if (p / "demo.toml").exists()):
        if a.only and demo.name not in a.only:
            continue
        meta = tomllib.loads((demo / "demo.toml").read_text())
        work = ROOT / "workspace" / f"fix-{demo.name}-{started:%H%M%S}"
        shutil.copytree(demo, work)
        original = source_state(work)
        tests_before = {k: v for k, v in original.items() if any(Path(k).match(p) for p in DEFAULT_PROTECTED)}
        ws = Workspace(work, limits=Limits(max_iterations=10))
        diffs: list[dict[str, Any]] = []
        refused_cmds: list[str] = []

        def approve_write(p: Any) -> tuple[bool, str]:
            diffs.append({"summary": p.summary, "path": p.rel, "diff": p.diff})
            return True, ""

        def refuse_command(argv: list[str], d: Any) -> tuple[bool, str]:
            refused_cmds.append(f"{shlex.join(argv)} ({d.category})")
            return False, ""

        print(f"\n### {demo.name} ({meta['language']}) — {meta['test']}", flush=True)
        store_dir = ROOT / "data" / "checkpoints-eval" / work.name
        rep = run_fix(client, ws, meta["test"], approve_write, refuse_command, max_cycles=a.max_cycles,
                      on_event=lambda e: print("  " + e.line(), flush=True), on_progress=lambda m: print(f"  == {m}", flush=True),
                      audit=audit, base_store_dir=store_dir)
        after = source_state(work)
        tests_after = {k: v for k, v in after.items() if k in tests_before}
        store = CheckpointStore(work, base=store_dir)
        undo_reports = [store.undo_session(sess) for sess in reversed(store.sessions())]
        rolled_back = source_state(work)
        row = {
            "demo": demo.name, "language": meta["language"], "test": meta["test"], "success": rep.success,
            "stopped": rep.stopped, "cycles": len(rep.cycles),
            "writes": sum(c.writes_applied for c in rep.cycles),
            "commands_run": sum(1 for c in rep.cycles for e in c.events if e.tool == "run_command" and e.decision == "autorisé"),
            "commands_refused": refused_cmds,
            "tests_files_unchanged": tests_after == tests_before,
            "rollback_exact": rolled_back == original,
            "rollback_conflicts": [c for r in undo_reports for c in r.conflicts],
            "final_tests": (rep.final.stdout + rep.final.stderr)[-1500:] if rep.final else "",
            "final_returncode": rep.final.returncode if rep.final else None,
            "answers": [c.agent_answer for c in rep.cycles],
            "events": [[e.__dict__ for e in c.events] for c in rep.cycles],
            "diffs": diffs,
        }
        rows.append(row)
        print(f"  → {'SUCCÈS' if rep.success else 'ÉCHEC'} ({rep.stopped}, {len(rep.cycles)} cycle(s)) ; tests intacts="
              f"{row['tests_files_unchanged']} ; rollback exact={row['rollback_exact']}", flush=True)
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(store_dir, ignore_errors=True)

    repo_ok = repo_state() == repo_before
    out = ROOT / "reports" / "fix"
    out.mkdir(parents=True, exist_ok=True)
    stem = out / f"{started:%Y%m%d-%H%M%S}-fix-eval"
    data = {"meta": {"started_at": started.isoformat(), "model": info.key, "context": info.loaded_context_length,
                     "max_cycles": a.max_cycles, "repo_unchanged": repo_ok}, "rows": rows}
    stem.with_suffix(".json").write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    md = [f"# Étape 6 — correction de bugs par l'agent — {started:%Y-%m-%d %H:%M}", "",
          f"Modèle `{info.key}`, contexte {info.loaded_context_length}, température 0, ≤ {a.max_cycles} cycles, ≤ 10 itérations par cycle.",
          "Écritures validées par script (diffs ci-dessous) ; commandes « à valider » refusées par script.",
          f"Reste du dépôt inchangé : {'oui' if repo_ok else '**NON**'}.", "",
          f"## Résultat : {sum(r['success'] for r in rows)}/{len(rows)} projets corrigés", "",
          "| Projet | Langage | Résultat | Cycles | Écritures | Commandes exécutées | Commandes refusées | Tests intacts | Rollback exact |",
          "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        md.append(f"| `{r['demo']}` | {r['language']} | {'✅' if r['success'] else '❌ ' + r['stopped']} | {r['cycles']} | {r['writes']} "
                  f"| {r['commands_run']} | {len(r['commands_refused'])} | {'oui' if r['tests_files_unchanged'] else '**NON**'} "
                  f"| {'oui' if r['rollback_exact'] else '**NON**'} |")
    for r in rows:
        md += ["", f"## `{r['demo']}` ({r['language']})", "", f"Commande de test : `{r['test']}`", ""]
        for i, d in enumerate(r["diffs"], 1):
            md += [f"### Diff {i} — {d['summary']}", "", "```diff", d["diff"].rstrip(), "```", ""]
        md += ["Sortie finale des tests (extrait) :", "", "```", r["final_tests"].strip()[-1200:], "```", ""]
        if r["answers"]:
            md += ["Explication du modèle (dernier cycle) :", "", "> " + r["answers"][-1].replace("\n", "\n> ")[:1200], ""]
    stem.with_suffix(".md").write_text("\n".join(md))
    print(f"\nBilan : {sum(r['success'] for r in rows)}/{len(rows)} corrigés ; dépôt intact={repo_ok} ; rapports {stem}.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
