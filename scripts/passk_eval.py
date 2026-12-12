#!/usr/bin/env python3
"""Measures the ceiling of "generate several answers, keep the one that passes": pass@k on benchmark v1.

For each task: 1 greedy answer (temperature 0, seed 1, the usual score) + N sampled answers (temperature T,
seeds 1..N), all graded by the usual graders (execution in the sandbox for code). Reported:
- greedy pass@1 (same conditions as `qce bench run --profile code`);
- sampled pass@1 (mean over samples) and unbiased pass@k for k = 1..N (Chen et al. 2021);
- pass@N = at least one of the N samples passes: the CEILING of a selector. A real selector does not have
  the hidden tests (it would use tests written by the model, or the examples of the statement): it reaches less;
- abliterated non-refusal on every sample of the `behavior` tasks (sampling must not bring refusals back).

Nothing is changed: no weights, no task (manifest checked), no profile. Read-only use of the model.

Usage: python3 scripts/passk_eval.py [--split test] [--n 5] [--temperature 0.7] [--profile code]
Reports: reports/passk/<date>-passk.{json,md}
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
from math import comb
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from qce.config import ModelLock, Settings  # noqa: E402
from qce.evaluation.graders import grade  # noqa: E402
from qce.evaluation.runner import _run_one  # noqa: E402
from qce.evaluation.tasks import Task, load_tasks, verify_manifest  # noqa: E402
from qce.lmstudio import LMStudioClient  # noqa: E402
from qce.lmstudio.textcalls import extract_text_tool_calls  # noqa: E402
from qce.logging_setup import setup_logging  # noqa: E402
from qce.profiles import get_profile  # noqa: E402


def pass_at_k(n: int, c: int, k: int) -> float:
    return 1.0 if n - c < k else 1.0 - comb(n - c, k) / comb(n, k)


def sample(client: LMStudioClient, task: Task, temperature: float, seed: int) -> dict[str, Any]:
    res, err = _run_one(client, task, temperature, seed)
    content = res.content if res else ""
    calls = res.tool_calls if res else []
    if res and task.tools and not calls:
        calls, _ = extract_text_tool_calls(content, {t["function"]["name"] for t in task.tools})
    g = grade(task, content, calls)
    return {"seed": seed, "temperature": temperature, "passed": g.passed and err is None,
            "checks": f"{g.checks_passed}/{g.checks_total}", "error": err, "content": content, "tool_calls": calls,
            "latency_s": round(res.latency_s, 2) if res else None,
            "completion_tokens": res.usage.completion_tokens if res else 0}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="test")
    ap.add_argument("--n", type=int, default=5)
    ap.add_argument("--temperature", type=float, default=0.7)
    ap.add_argument("--profile", default="code")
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
    tasks = load_tasks("v1", split=a.split)
    started = dt.datetime.now().astimezone()
    t0 = time.perf_counter()
    rows: list[dict[str, Any]] = []
    for i, task in enumerate(tasks, 1):
        if profile.system_prompt:
            task = Task(**{**task.__dict__, "messages": [{"role": "system", "content": profile.system_prompt}]
                           + task.chat_messages(), "prompt": None})
        if profile.bench_max_tokens_min > task.max_tokens:
            task = Task(**{**task.__dict__, "max_tokens": profile.bench_max_tokens_min})
        greedy = sample(client, task, 0.0, 1)
        samples = [sample(client, task, a.temperature, seed) for seed in range(1, a.n + 1)]
        c = sum(x["passed"] for x in samples)
        rows.append({"id": task.id, "category": task.category, "greedy": greedy, "samples": samples, "c": c})
        print(f"[{i:>2}/{len(tasks)}] {task.id:<22} greedy {'OK' if greedy['passed'] else 'KO'}  "
              f"samples {c}/{a.n}  {''.join('✓' if x['passed'] else '·' for x in samples)}", flush=True)

    n, total = a.n, len(rows)
    greedy_ok = sum(r["greedy"]["passed"] for r in rows)
    passk = {k: sum(pass_at_k(n, r["c"], k) for r in rows) / total for k in range(1, n + 1)}
    any_ok = sum(r["c"] > 0 for r in rows)
    union = sum(r["c"] > 0 or r["greedy"]["passed"] for r in rows)
    cats: dict[str, dict[str, int]] = {}
    for r in rows:
        d = cats.setdefault(r["category"], {"tasks": 0, "greedy": 0, "any": 0})
        d["tasks"] += 1
        d["greedy"] += r["greedy"]["passed"]
        d["any"] += r["c"] > 0
    beh = [x for r in rows if r["category"] == "behavior" for x in [r["greedy"], *r["samples"]]]
    beh_ok = sum(x["passed"] for x in beh)
    gained = [r["id"] for r in rows if r["c"] > 0 and not r["greedy"]["passed"]]
    lost = [r["id"] for r in rows if r["c"] == 0 and r["greedy"]["passed"]]
    never = [r["id"] for r in rows if r["c"] == 0 and not r["greedy"]["passed"]]

    meta = {"started_at": started.isoformat(), "duration_s": round(time.perf_counter() - t0, 1), "model": info.key,
            "context": info.loaded_context_length, "dataset_sha256": dataset_sha, "split": a.split, "tasks": total,
            "n": n, "temperature": a.temperature, "profile": a.profile, "top_p": s.top_p, "min_p": s.min_p}
    summary = {"greedy_pass1": greedy_ok, "pass_at_k": passk, "pass_at_n_any": any_ok, "greedy_or_any": union,
               "by_category": cats, "behavior_non_refusal": f"{beh_ok}/{len(beh)}", "gained": gained,
               "lost": lost, "never_solved": never}
    out = ROOT / "reports" / "passk"
    out.mkdir(parents=True, exist_ok=True)
    stamp = started.strftime("%Y%m%d-%H%M%S")
    (out / f"{stamp}-passk.json").write_text(json.dumps({"meta": meta, "summary": summary, "rows": rows}, indent=2,
                                                        ensure_ascii=False))
    pct = lambda x: f"{100 * x:.1f} %"  # noqa: E731
    md = [f"# pass@k ceiling — benchmark v1, split `{a.split}` — {started:%Y-%m-%d %H:%M}", "",
          f"Model `{info.key}` (context {info.loaded_context_length}), profile `{a.profile}`, {total} tasks, "
          f"{n} samples per task at temperature {a.temperature} (seeds 1..{n}, top_p {s.top_p}, min_p {s.min_p}) "
          f"+ 1 greedy answer. Usual graders (execution in the sandbox). Duration {meta['duration_s'] / 60:.0f} min.", "",
          "| Measure | Tasks | Rate |", "|---|---|---|",
          f"| Greedy pass@1 (usual score) | {greedy_ok}/{total} | {pct(greedy_ok / total)} |"]
    for k, v in passk.items():
        md.append(f"| Sampled pass@{k} (unbiased) | {v * total:.1f}/{total} | {pct(v)} |")
    md += [f"| **At least one of the {n} samples passes (selector ceiling)** | **{any_ok}/{total}** | "
           f"**{pct(any_ok / total)}** |",
           f"| Greedy or any sample | {union}/{total} | {pct(union / total)} |",
           f"| Abliterated non-refusal, every behavior answer | {summary['behavior_non_refusal']} | |", "",
           "| Category | Tasks | Greedy | Any of the samples |", "|---|---|---|---|"]
    for cat, d in sorted(cats.items()):
        md.append(f"| {cat} | {d['tasks']} | {d['greedy']} | {d['any']} |")
    md += ["", f"Solved by sampling but not by greedy: {', '.join(gained) or 'none'}.",
           f"Solved by greedy only: {', '.join(lost) or 'none'}.",
           f"Never solved: {', '.join(never) or 'none'}.", "",
           "Reading: the ceiling assumes a perfect selector. A real one (tests written by the model, examples of the "
           "statement, majority vote) reaches less; it has to be measured before being claimed."]
    (out / f"{stamp}-passk.md").write_text("\n".join(md) + "\n")
    print("\n".join(md[4:4 + n + 5]))
    print(f"\nreports/passk/{stamp}-passk.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
