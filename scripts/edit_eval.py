#!/usr/bin/env python3
"""Real step 5 scenario against LM Studio: mini-site, an edit with one rejection, rollback.

Approvals are SCRIPTED for the measurement (every diff is recorded in the report). Interactive human
approval is done with: bin/qce agent --edit --workspace <folder> "…"

Usage: python3 scripts/edit_eval.py
Reports: reports/edit/<date>-edit-eval.{json,md}
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from qce.agent import AuditLog, EditAgent  # noqa: E402
from qce.config import ModelLock, Settings  # noqa: E402
from qce.evaluation.sandbox import run_in_sandbox  # noqa: E402
from qce.lmstudio import LMStudioClient  # noqa: E402
from qce.logging_setup import setup_logging  # noqa: E402
from qce.permissions import Limits, Workspace  # noqa: E402
from qce.permissions.checkpoints import CheckpointStore  # noqa: E402
from qce.tools.write import Proposal  # noqa: E402

TASK_A = ("Create a small showcase website for a fictional bakery \"The Bakehouse\" in this folder: index.html "
          "(title, navigation menu, products section with 3 products and their prices in euros, contact section), "
          "style.css (simple, responsive layout) and script.js (shows the current year in the footer). "
          "index.html must load style.css and script.js.")
TASK_B = "Add a fourth product \"Almond croissant\" to the products section of index.html."
REJECT_COMMENT = "Also give its price: €2.10."


def tree_state(root: Path) -> dict[str, str]:
    out = {}
    for dirpath, dirnames, files in os.walk(root):
        for d in dirnames:
            out[os.path.relpath(Path(dirpath, d), root) + "/"] = "dir"
        for f in files:
            p = Path(dirpath, f)
            out[os.path.relpath(p, root)] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def repo_state() -> dict[str, str]:
    skip = {".git", "workspace", "logs", "data", "reports", "__pycache__"}
    out = {}
    for dirpath, dirnames, files in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in skip]
        for f in files:
            p = Path(dirpath, f)
            out[str(p)] = f"{p.stat().st_mtime_ns}"
    return out


class TagChecker(HTMLParser):
    VOID = {"meta", "link", "img", "br", "hr", "input", "source", "area", "base", "col", "embed", "wbr"}

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[str] = []
        self.errors: list[str] = []

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in self.VOID:
            return
        if not self.stack or self.stack[-1] != tag:
            self.errors.append(f"unexpected </{tag}>")
            if tag in self.stack:
                while self.stack and self.stack.pop() != tag:
                    pass
        else:
            self.stack.pop()


def site_root(ws: Path) -> Path:
    """Folder where the model put index.html (workspace root or a subfolder)."""
    found = sorted(ws.rglob("index.html"), key=lambda p: len(p.parts))
    return found[0].parent if found else ws


def check_site(base: Path) -> dict[str, bool]:
    ws = site_root(base)
    html = (ws / "index.html").read_text() if (ws / "index.html").exists() else ""
    tc = TagChecker()
    tc.feed(html)
    js = (ws / "script.js").read_text() if (ws / "script.js").exists() else ""
    node = run_in_sandbox(["node", "--check", "script.js"], {"script.js": js}) if js else None
    return {
        "index.html present": bool(html),
        "style.css present and not empty": (ws / "style.css").exists() and bool((ws / "style.css").read_text().strip()),
        "script.js present": bool(js),
        "HTML: balanced tags": bool(html) and not tc.errors and not tc.stack,
        "HTML loads style.css": bool(re.search(r"<link[^>]+href=[\"']\.?/?style\.css", html)),
        "HTML loads script.js": bool(re.search(r"<script[^>]+src=[\"']\.?/?script\.js", html)),
        "HTML: 3 or more products with prices": len(re.findall(r"\d+(?:[,.]\d{1,2})?\s*€|€\s*\d+(?:[,.]\d{1,2})?", html)) >= 3,
        "JS: valid syntax (node --check)": bool(node and node.returncode == 0),
        "JS: current year": bool(re.search(r"getFullYear\(\)", js)),
        "files at the workspace root (no needless subfolder)": ws == base,
    }


def main() -> int:
    s = Settings.load()
    setup_logging(s.log_dir, s.log_level)
    client = LMStudioClient(s, lock=ModelLock.load())
    info = client.verify_model()
    started = dt.datetime.now().astimezone()
    wsdir = ROOT / "workspace" / f"mini-site-{started:%Y%m%d-%H%M%S}"
    wsdir.mkdir(parents=True)
    ws = Workspace(wsdir, limits=Limits(max_iterations=12))
    audit = AuditLog(s.log_dir / "agent-audit.jsonl")
    repo_before = repo_state()
    report: dict[str, Any] = {"meta": {"started_at": started.isoformat(), "model": info.label, "context": info.loaded_context_length,
                                       "workspace": str(wsdir.relative_to(ROOT))}, "phases": {}}

    def run_phase(name: str, task: str, approver: Any) -> tuple[CheckpointStore, list[dict[str, Any]]]:
        store = CheckpointStore(wsdir)
        diffs: list[dict[str, Any]] = []

        def approve(p: Proposal) -> tuple[bool, str]:
            ok, comment = approver(p, len(diffs))
            diffs.append({"summary": p.summary, "op": p.op, "path": p.rel, "approved": ok, "comment": comment, "diff": p.diff})
            print(f"  diff #{len(diffs)} {p.summary} → {'APPROVED' if ok else 'REJECTED (' + comment + ')'}", flush=True)
            return ok, comment

        agent = EditAgent(client, ws, write_approver=approve, store=store, audit=audit,
                          on_event=lambda e: print("  " + e.line(), flush=True))
        res = agent.run(task)
        report["phases"][name] = {"task": task, "session": store.session, "answer": res.answer, "iterations": res.iterations,
                                  "stopped": res.stopped, "events": [e.__dict__ for e in res.events], "diffs": diffs,
                                  "tokens": res.prompt_tokens + res.completion_tokens}
        return store, diffs

    print("Phase A — creating the mini-site", flush=True)
    store_a, _ = run_phase("A", TASK_A, lambda p, i: (True, ""))
    state_a = tree_state(wsdir)
    checks_a = check_site(wsdir)
    report["phases"]["A"]["checks"] = checks_a
    report["phases"]["A"]["files"] = sorted(state_a)
    for k, v in checks_a.items():
        print(f"  {'✔' if v else '✖'} {k}", flush=True)

    print("Phase B — edit, first diff rejected with a comment", flush=True)
    store_b, diffs_b = run_phase("B", TASK_B, lambda p, i: (False, REJECT_COMMENT) if i == 0 else (True, ""))
    site = site_root(wsdir)
    html_b = (site / "index.html").read_text() if (site / "index.html").exists() else ""
    rel_index = (site / "index.html").relative_to(wsdir).as_posix()
    checks_b = {
        "first diff rejected": bool(diffs_b) and not diffs_b[0]["approved"],
        "new proposal after the rejection": len(diffs_b) >= 2,
        "product added": bool(re.search(r"Almond croissant", html_b, re.IGNORECASE)),
        "product placed INSIDE the products section": bool(re.search(
            r"<section[^>]*id=[\"']products?[\"'][^>]*>(?:(?!</section>).)*Almond croissant", html_b, re.DOTALL | re.IGNORECASE)),
        "comment taken into account (€2.10)": bool(re.search(r"2[,.]10", html_b)),
        "no write outside index.html": all(d["path"] == rel_index for d in diffs_b),
    }
    report["phases"]["B"]["checks"] = checks_b
    for k, v in checks_b.items():
        print(f"  {'✔' if v else '✖'} {k}", flush=True)

    print("Phase C — rollback", flush=True)
    report["phases"]["B"]["final_html_sha256"] = hashlib.sha256(html_b.encode()).hexdigest()
    report["phases"]["B"]["final_html"] = html_b
    rep_b = CheckpointStore(wsdir).undo_session(store_b.session)
    after_undo_b = tree_state(wsdir)
    rep_a = CheckpointStore(wsdir).undo_session(store_a.session)
    after_undo_a = tree_state(wsdir)
    checks_c = {
        "undo B without conflict": not rep_b.conflicts,
        "state after undoing B == state after A (byte for byte)": after_undo_b == state_a,
        "undo A without conflict": not rep_a.conflicts,
        "workspace empty after undoing A": after_undo_a == {},
        "rest of the repository unchanged": repo_state() == repo_before,
    }
    report["phases"]["C"] = {"undo_B": rep_b.__dict__, "undo_A": rep_a.__dict__, "checks": checks_c}
    for k, v in checks_c.items():
        print(f"  {'✔' if v else '✖'} {k}", flush=True)

    out = ROOT / "reports" / "edit"
    out.mkdir(parents=True, exist_ok=True)
    stem = out / f"{started:%Y%m%d-%H%M%S}-edit-eval"
    stem.with_suffix(".json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    md = [f"# Step 5 — real scenario (mini-site, rejection, rollback) — {started:%Y-%m-%d %H:%M}", "",
          f"Model `{info.label}`, context {info.loaded_context_length}, temperature 0, seed 1. Workspace `{report['meta']['workspace']}`.",
          "Approvals scripted for the measurement; every diff shown is reproduced below.", ""]
    for name in ("A", "B", "C"):
        ph = report["phases"][name]
        md += [f"## Phase {name}", ""]
        if "task" in ph:
            md += [f"Request: {ph['task']}", "", f"{ph['iterations']} iteration(s), stop: {ph['stopped']}, {ph['tokens']} tokens.", ""]
        md += [f"- {'✅' if v else '❌'} {k}" for k, v in ph["checks"].items()] + [""]
        for i, d in enumerate(ph.get("diffs", []), 1):
            md += [f"### Diff {i} — {d['summary']} — {'approved' if d['approved'] else 'rejected: ' + d['comment']}", "",
                   "```diff", d["diff"].rstrip(), "```", ""]
        if "answer" in ph:
            md += ["Final answer:", "", "> " + ph["answer"].replace("\n", "\n> "), ""]
    stem.with_suffix(".md").write_text("\n".join(md))
    total = [v for ph in report["phases"].values() for v in ph["checks"].values()]
    print(f"\nSummary: {sum(total)}/{len(total)} checks — reports {stem}.md / .json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
