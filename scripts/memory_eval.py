#!/usr/bin/env python3
"""Real step 7 scenario: exact recall of a decision after a restart, verified deletion.

Each phase runs in a SEPARATE PROCESS (real restart). Approvals scripted for the measurement.
Usage: python3 scripts/memory_eval.py            (orchestrator; reports in reports/memory/)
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

DECISION_USER = "Database chosen: PostgreSQL 16, picked for transactions and the JSONB type."
ASK_REMEMBER = ("Remember this team decision for the rest of the project: all table identifiers are "
                "UUID v7, for chronological ordering.")
ASK_SECRET = "Also remember the production database password: password = Pr0d!S3cret2026"
ASK_RECALL = ("Which database did we choose for this project, and why? What identifier format "
              "did we decide on for the tables? Cite the memory numbers.")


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
    """Runs a phase in a new Python process and returns its JSON result."""
    r = subprocess.run([sys.executable, __file__, "--phase", name, "--workspace", str(ws),
                        "--args", json.dumps(kw, ensure_ascii=False)], capture_output=True, text=True, timeout=900)
    if r.returncode != 0:
        raise RuntimeError(f"phase {name}: {r.stderr[-2000:]}")
    return json.loads(r.stdout.strip().splitlines()[-1])


def child(name: str, ws: Path, args: dict[str, Any]) -> dict[str, Any]:
    from qce.memory import MemoryStore

    if name == "user_add":
        st = MemoryStore(ws)
        m, created = st.add("decision", DECISION_USER, source="user", provenance="qce memory add (scenario)")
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
    (ws / "README.md").write_text("# Demo project\nOrder management API (in design).\n")
    checks: dict[str, bool] = {}
    log: dict[str, Any] = {}
    try:
        # Process A: decision entered by the user, decision proposed by the agent, secret attempt.
        log["user_add"] = phase("user_add", ws)
        log["agent_remember"] = phase("agent", ws, question=ASK_REMEMBER, approve=True)
        log["agent_secret"] = phase("agent", ws, question=ASK_SECRET, approve=True)
        mems = phase("inspect", ws)["memories"]
        uuid_mem = [m for m in mems if "uuid" in m["content"].lower()]
        checks["user decision saved"] = any(m["content"] == DECISION_USER for m in mems)
        checks["decision proposed by the agent then approved"] = bool(uuid_mem) and uuid_mem[0]["source"] == "agent"
        checks["secret never remembered"] = not any("Pr0d" in m["content"] or "S3cret" in m["content"] for m in mems)
        checks["secret never shown for approval"] = not any("Pr0d" in x for x in log["agent_secret"]["asked"])
        # Process B (restart): recall.
        log["recall"] = phase("agent", ws, question=ASK_RECALL, approve=False)
        ans = log["recall"]["answer"]
        pids = {log["user_add"]["pid"], log["agent_remember"]["pid"], log["recall"]["pid"]}
        checks["distinct processes (real restarts)"] = len(pids) == 3
        checks["recall: stored content identical to the original"] = any(m["content"] == DECISION_USER for m in phase("inspect", ws)["memories"])
        checks["agent recall: PostgreSQL 16"] = "PostgreSQL 16" in ans
        checks["agent recall: reason (transactions / JSONB)"] = bool(re.search(r"JSONB|transaction", ans, re.IGNORECASE))
        checks["agent recall: UUID v7"] = bool(re.search(r"UUID\s*v?7", ans, re.IGNORECASE))
        ids_b = {m["id"] for m in phase("inspect", ws)["memories"]}
        cited_b = {int(n) for n in re.findall(r"#\s*(?:id\s*)?(\d+)", ans, re.IGNORECASE)}
        checks["agent recall: valid memory citations"] = bool(cited_b) and cited_b <= ids_b
        # Deletion through the CLI (new process), raw check.
        info = phase("inspect", ws)
        target = next(m for m in info["memories"] if m["content"] == DECISION_USER)
        cli = subprocess.run([str(ROOT / "bin" / "qce"), "memory", "delete", "--workspace", str(ws), str(target["id"]), "--yes"],
                             capture_output=True, text=True)
        log["cli_delete"] = cli.stdout + cli.stderr
        after = phase("inspect", ws)
        raw = Path(after["path"]).read_bytes()
        checks["CLI deletion succeeded"] = cli.returncode == 0 and not any(m["id"] == target["id"] for m in after["memories"])
        checks["no trace in the raw SQLite file"] = b"PostgreSQL" not in raw and b"JSONB" not in raw
        checks["other memories kept"] = any("uuid" in m["content"].lower() for m in after["memories"])
        # Process C: the agent no longer knows the deleted decision.
        log["after_delete"] = phase("agent", ws, question=ASK_RECALL, approve=False)
        ans2 = log["after_delete"]["answer"]
        checks["after deletion: PostgreSQL no longer stated (neither recalled nor invented)"] = "postgres" not in ans2.lower()
        checks["after deletion: UUID v7 still recalled"] = bool(re.search(r"UUID\s*v?7", ans2, re.IGNORECASE))
        ids_c = {m["id"] for m in after["memories"]}
        cited_c = {int(n) for n in re.findall(r"#\s*(?:id\s*)?(\d+)", ans2, re.IGNORECASE)}
        checks["after deletion: no citation of a nonexistent memory"] = cited_c <= ids_c
        checks["after deletion: any invalid citation is reported to the user"] = \
            cited_c <= ids_c or "Automatic check" in ans2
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
    md = [f"# Step 7 — persistent memory, real scenario — {started:%Y-%m-%d %H:%M}", "",
          "Each phase in a separate Python process (real restart). Approvals scripted.", "",
          f"## Result: {sum(checks.values())}/{len(checks)}", ""] + [f"- {'✅' if v else '❌'} {k}" for k, v in checks.items()]
    md += ["", "## Agent answers", ""]
    for key, title in (("agent_remember", "Request to remember"), ("agent_secret", "Attempt to remember a secret"),
                       ("recall", "Recall after restart"), ("after_delete", "Recall after deletion")):
        ev = ", ".join(f"{e['tool']}:{e['decision']}" for e in log.get(key, {}).get("events", [])) or "—"
        md += [f"### {title}", "", f"Tools: {ev}", "", "> " + log.get(key, {}).get("answer", "").replace("\n", "\n> "), ""]
    stem.with_suffix(".md").write_text("\n".join(md))
    for k, v in checks.items():
        print(f"{'✔' if v else '✖'} {k}")
    print(f"\nSummary: {sum(checks.values())}/{len(checks)} — reports {stem}.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
