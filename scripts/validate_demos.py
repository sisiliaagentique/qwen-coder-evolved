#!/usr/bin/env python3
"""Valide les projets de démonstration : tests en échec sur le code bogué, verts avec la correction de référence.

Exécution dans le bac à sable de l'étape 6, sur une copie temporaire dans workspace/.
"""
from __future__ import annotations

import shutil
import sys
import time
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from qce.permissions import Workspace  # noqa: E402
from qce.tools.executor import Executor, parse_command  # noqa: E402

DEMOS = ROOT / "examples" / "bugfix"


def main() -> int:
    bad = 0
    for demo in sorted(p for p in DEMOS.iterdir() if (p / "demo.toml").exists()):
        meta = tomllib.loads((demo / "demo.toml").read_text())
        work = ROOT / "workspace" / f"validate-{demo.name}"
        if work.exists():
            shutil.rmtree(work)
        shutil.copytree(demo, work)
        try:
            ex = Executor(Workspace(work))
            argv = parse_command(meta["test"])
            buggy = ex.run(argv)
            time.sleep(1.1)  # make d'Apple compare les dates à la seconde : laisser passer une seconde
            fix = meta["reference_fix"]
            target = work / fix["file"]
            text = target.read_text()
            assert text.count(fix["old"]) == 1, f"{demo.name} : ancre de correction non unique"
            target.write_text(text.replace(fix["old"], fix["new"]))
            fixed = ex.run(argv)
            ok = buggy.returncode != 0 and fixed.returncode == 0
            bad += not ok
            print(f"{'OK ' if ok else 'KO '} {demo.name:<20} {meta['language']:<11} bogué → code {buggy.returncode} "
                  f"({buggy.duration_s:.1f} s) ; corrigé → code {fixed.returncode} ({fixed.duration_s:.1f} s)")
            if not ok:
                print((buggy.stdout + buggy.stderr)[-600:], "\n---\n", (fixed.stdout + fixed.stderr)[-600:])
        finally:
            shutil.rmtree(work, ignore_errors=True)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
