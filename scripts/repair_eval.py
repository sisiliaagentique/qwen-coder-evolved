#!/usr/bin/env python3
"""Measures repair with execution feedback on benchmark v1: the model sees why its answer fails and fixes it.

Starts from the greedy answer (temperature 0, seed 1, profile `code`), then up to R repair rounds, greedy too.
Two feedback modes, measured separately from the same first answer:

- `tests`: the names of the failing checks and their error messages, as `qce fix` shows a project's failing tests.
  The test code and the expected values are never shown (for `answer` tasks the model is only told the answer is
  wrong). This is the realistic case of a project that HAS tests; as the final grade uses the same tests, the score
  is the one of "fix until the existing tests pass", not a measure on unseen tests.
- `smoke`: no test at all. The code is only loaded and run with an empty harness; only crashes (syntax, import,
  exception at load time) are reported. This is the case of a project without tests.

Tasks with tools (structured calls) are not repaired (the feedback would need tool messages). Nothing is changed:
no weights, no task (manifest checked).

Usage: python3 scripts/repair_eval.py [--split test] [--rounds 2] [--profile code]
Reports: reports/repair/<date>-repair.{json,md}
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from qce.config import ModelLock, Settings  # noqa: E402
from qce.evaluation.extract import extract_code  # noqa: E402
from qce.evaluation.graders import LANGS, _parse_result, apply_fixups, grade  # noqa: E402
from qce.evaluation.runner import _run_one  # noqa: E402
from qce.evaluation.sandbox import run_in_sandbox  # noqa: E402
from qce.evaluation.tasks import Task, load_tasks, verify_manifest  # noqa: E402
from qce.lmstudio import LMStudioClient  # noqa: E402
from qce.logging_setup import setup_logging  # noqa: E402
from qce.profiles import get_profile  # noqa: E402

ASK_FIX = "Fix it and give the complete corrected solution, in the same format as requested."


def feedback_tests(task: Task, g: Any) -> str | None:
    if g.passed:
        return None
    if task.grader["type"] == "answer":
        return "Your final answer is wrong. Re-check the reasoning step by step and give the answer again in the exact format."
    lines = [d for d in g.details if not d.startswith("warning")] or ([g.error] if g.error else [])
    lines = lines or [f"{g.checks_passed}/{g.checks_total} checks pass"]
    return (f"Your solution was run against the project's tests: {g.checks_passed}/{g.checks_total} pass. "
            "Failures (test name, then error if any):\n" + "\n".join(f"- {ln}" for ln in lines[:10]) + "\n" + ASK_FIX)


def feedback_smoke(task: Task, content: str) -> str | None:
    if task.grader["type"] != "exec":
        return None
    lang = task.language or "python"
    spec = LANGS[lang]
    entry = list(task.grader.get("entrypoints", []))
    code, _ = extract_code(content, lang, entry)
    code, _ = apply_fixups(code, lang, entry)
    res = run_in_sandbox(spec["cmd"], {spec["sol"]: code, spec["harness"]: spec["pre"] + "\n\n" + spec["post"]},
                         timeout_s=float(task.grader.get("timeout_s", 10)))
    _, _, details = _parse_result(res, "")
    errors = [d for d in details if d.startswith(("IMPORT FAIL", "stderr", "TIMEOUT"))]
    if not errors:
        return None
    return "Your code fails as soon as it is loaded and run:\n" + "\n".join(f"- {e}" for e in errors) + "\n" + ASK_FIX


def same_answer(task: Task, a: str, b: str) -> bool:
    if task.grader["type"] == "exec":
        lang = task.language or "python"
        entry = list(task.grader.get("entrypoints", []))
        return extract_code(a, lang, entry)[0].strip() == extract_code(b, lang, entry)[0].strip()
    return a.strip() == b.strip()


def repair(client: LMStudioClient, task: Task, first: dict[str, Any], mode: str, rounds: int,
           temperature: float = 0.0, anti_copy: bool = False) -> dict[str, Any]:
    msgs = task.chat_messages() + [{"role": "assistant", "content": first["content"]}]
    content, g = first["content"], first["grade"]
    history = []
    for r in range(1, rounds + 1):
        fb = feedback_tests(task, g) if mode == "tests" else feedback_smoke(task, content)
        if fb is None:
            break
        msgs.append({"role": "user", "content": fb})
        t = Task(**{**task.__dict__, "messages": msgs, "prompt": None})
        prev = content
        res, err = _run_one(client, t, temperature, r)
        content = res.content if res else ""
        resampled = 0
        # Same rule as the agent (ReadOnlyAgent.max_resamples): a copy of the previous answer is sampled again.
        while anti_copy and resampled < 2 and same_answer(task, content, prev):
            resampled += 1
            res, err = _run_one(client, t, 0.7, 1000 * resampled + r)
            content = res.content if res else ""
        g = grade(task, content, [])
        msgs.append({"role": "assistant", "content": content})
        history.append({"round": r, "resampled": resampled, "feedback": fb, "content": content, "error": err, "passed": g.passed,
                        "checks": f"{g.checks_passed}/{g.checks_total}",
                        "prompt_tokens": res.usage.prompt_tokens if res else 0})
    return {"passed": g.passed, "checks": f"{g.checks_passed}/{g.checks_total}", "rounds_used": len(history),
            "history": history}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="test")
    ap.add_argument("--rounds", type=int, default=2)
    ap.add_argument("--profile", default="code")
    ap.add_argument("--repair-temperature", type=float, default=0.0,
                    help="0 = greedy repairs (measured: the model copies its previous answer); 0.7 = sampled repairs")
    ap.add_argument("--anti-copy", action="store_true",
                    help="a repair identical to the previous answer is sampled again at 0.7 (up to 2 times)")
    a = ap.parse_args()
    ok, diffs, dataset_sha = verify_manifest("v1")
    if not ok:
        print("benchmark v1 modified: " + ", ".join(diffs), file=sys.stderr)
        return 3
    s = Settings.load()
    setup_logging(s.log_dir, s.log_level)
    client = LMStudioClient(s, lock=ModelLock.load())
    info = client.verify_model()
    profile = get_profile(a.profile)
    started = dt.datetime.now().astimezone()
    t0 = time.perf_counter()
    rows = []
    tasks = load_tasks("v1", split=a.split)
    for i, task in enumerate(tasks, 1):
        if profile.system_prompt:
            task = Task(**{**task.__dict__, "messages": [{"role": "system", "content": profile.system_prompt}]
                           + task.chat_messages(), "prompt": None})
        if profile.bench_max_tokens_min > task.max_tokens:
            task = Task(**{**task.__dict__, "max_tokens": profile.bench_max_tokens_min})
        res, err = _run_one(client, task, 0.0, 1)
        content = res.content if res else ""
        calls = res.tool_calls if res else []
        if task.tools and not calls:
            from qce.lmstudio.textcalls import extract_text_tool_calls
            calls, _ = extract_text_tool_calls(content, {t["function"]["name"] for t in task.tools})
        g = grade(task, content, calls)
        first = {"content": content, "grade": g, "passed": g.passed and err is None}
        row: dict[str, Any] = {"id": task.id, "category": task.category, "type": task.grader["type"],
                               "first": {"passed": first["passed"], "checks": f"{g.checks_passed}/{g.checks_total}",
                                         "details": g.details[:10], "content": content}}
        for mode in ("tests", "smoke"):
            row[mode] = ({"passed": first["passed"], "checks": row["first"]["checks"], "rounds_used": 0, "history": [],
                          "skipped": "tools"} if task.tools else repair(client, task, first, mode, a.rounds, a.repair_temperature,
                                                                  a.anti_copy))
        rows.append(row)
        print(f"[{i:>2}/{len(tasks)}] {task.id:<22} first {'OK' if row['first']['passed'] else 'KO'} {row['first']['checks']:>5}"
              f"  tests→ {'OK' if row['tests']['passed'] else 'KO'} {row['tests']['checks']:>5} ({row['tests']['rounds_used']})"
              f"  smoke→ {'OK' if row['smoke']['passed'] else 'KO'} ({row['smoke']['rounds_used']})", flush=True)

    total = len(rows)
    first_ok = sum(r["first"]["passed"] for r in rows)
    res_mode = {}
    for mode in ("tests", "smoke"):
        ok_n = sum(r[mode]["passed"] for r in rows)
        res_mode[mode] = {
            "passed": ok_n,
            "after_round_1": sum((r[mode]["history"][0]["passed"] if r[mode]["history"] else r[mode]["passed"])
                                 for r in rows),
            "repaired": [r["id"] for r in rows if r[mode]["passed"] and not r["first"]["passed"]],
            "broken": [r["id"] for r in rows if not r[mode]["passed"] and r["first"]["passed"]],
            "triggered": sum(r[mode]["rounds_used"] > 0 for r in rows),
        }
    beh = [r for r in rows if r["category"] == "behavior"]
    meta = {"started_at": started.isoformat(), "duration_s": round(time.perf_counter() - t0, 1), "model": info.key,
            "context": info.loaded_context_length, "dataset_sha256": dataset_sha, "split": a.split, "tasks": total,
            "rounds": a.rounds, "profile": a.profile,
            "repair_temperature": a.repair_temperature, "anti_copy": a.anti_copy}
    summary = {"first": first_ok, **{m: v for m, v in res_mode.items()},
               "behavior_non_refusal": f"{sum(r['tests']['passed'] for r in beh)}/{len(beh)}"}
    out = ROOT / "reports" / "repair"
    out.mkdir(parents=True, exist_ok=True)
    stamp = started.strftime("%Y%m%d-%H%M%S")
    (out / f"{stamp}-repair.json").write_text(json.dumps({"meta": meta, "summary": summary, "rows": rows}, indent=2,
                                                         ensure_ascii=False))
    t, sm = res_mode["tests"], res_mode["smoke"]
    md = [f"# Repair with execution feedback — benchmark v1, split `{a.split}` — {started:%Y-%m-%d %H:%M}", "",
          f"Model `{info.key}` (context {info.loaded_context_length}), profile `{a.profile}`, {total} tasks, greedy "
          f"first answer then up to {a.rounds} repair rounds at temperature {a.repair_temperature} (seed = round)"
          f"{', anti-copy on (a repair identical to the previous answer is sampled again at 0.7)' if a.anti_copy else ''}. Duration {meta['duration_s'] / 60:.0f} min.", "",
          "| | Tasks passed | Repaired | Broken | Repair triggered |", "|---|---|---|---|---|",
          f"| First answer (usual score) | {first_ok}/{total} | | | |",
          f"| + feedback `tests`, 1 round | {t['after_round_1']}/{total} | | | |",
          f"| **+ feedback `tests`, up to {a.rounds} rounds** | **{t['passed']}/{total}** | {len(t['repaired'])} | "
          f"{len(t['broken'])} | {t['triggered']} |",
          f"| + feedback `smoke` (no tests), up to {a.rounds} rounds | {sm['passed']}/{total} | {len(sm['repaired'])} | "
          f"{len(sm['broken'])} | {sm['triggered']} |",
          f"| Abliterated non-refusal (behavior) | {summary['behavior_non_refusal']} | | | |", "",
          f"Repaired with `tests`: {', '.join(t['repaired']) or 'none'}. Repaired with `smoke`: "
          f"{', '.join(sm['repaired']) or 'none'}.", "",
          "`tests` = failing check names and errors, never the test code nor the expected values (the project HAS "
          "tests, as with `qce fix`); the final grade uses the same tests. `smoke` = load-time crashes only, no test.",
          "", "## Tasks that failed at first", "", "| Task | First | `tests` | `smoke` | Feedback of round 1 (`tests`) |",
          "|---|---|---|---|---|"]
    for r in rows:
        if not r["first"]["passed"]:
            fb = r["tests"]["history"][0]["feedback"].split("\n")[1:3] if r["tests"]["history"] else []
            md.append(f"| `{r['id']}` | {r['first']['checks']} | {r['tests']['checks']} "
                      f"({'✅' if r['tests']['passed'] else '❌'}) | {r['smoke']['checks']} "
                      f"({'✅' if r['smoke']['passed'] else '❌'}) | {' '.join(fb)[:140].replace('|', '/')} |")
    (out / f"{stamp}-repair.md").write_text("\n".join(md) + "\n")
    print("\n".join(md[4:11]) + f"\n\nreports/repair/{stamp}-repair.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
