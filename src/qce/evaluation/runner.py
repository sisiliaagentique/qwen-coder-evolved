"""Exécution du benchmark, validation des tâches et production des rapports JSON + Markdown."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import statistics
import time
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..config import MODEL_LOCK, ROOT
from ..lmstudio import ChatResult, LMStudioClient, LMStudioError
from .graders import LANGS, Grade, grade
from .sandbox import run_in_sandbox
from .sysinfo import MemorySampler, versions
from .tasks import Task, verify_manifest

if TYPE_CHECKING:
    from ..profiles import Profile

REPORTS_DIR = ROOT / "reports" / "benchmarks"

def response_fingerprint(content: str, tool_calls: list[dict[str, Any]]) -> str:
    """Empreinte d'une réponse. Ignore l'`id` des appels d'outils, généré aléatoirement par le serveur."""
    calls = [{k: v for k, v in c.items() if k != "id"} for c in tool_calls]
    return hashlib.sha256(json.dumps([content, calls], ensure_ascii=False, sort_keys=True).encode()).hexdigest()


# --------------------------------------------------------------------------- validation des tâches


def _reference_response(task: Task) -> tuple[str, list[dict[str, Any]]]:
    ref = task.reference or ""
    kind = task.grader["type"]
    if kind in {"exec", "static"}:
        return f"```{task.language}\n{ref}\n```", []
    if kind == "testgen":
        return f"```python\n{ref}\n```", []
    if kind == "answer":
        return f"RÉPONSE: {task.grader['expected'] if not isinstance(task.grader['expected'], list) else task.grader['expected'][0]}", []
    if kind == "tool_call" and ref.strip().startswith("["):
        return "", json.loads(ref)
    return ref, []


def validate_task(task: Task) -> list[str]:
    """Problèmes de la tâche elle-même (vide = tâche valide). N'appelle pas le modèle."""
    problems: list[str] = []
    if not task.reference:
        return ["pas de solution de référence"]
    content, calls = _reference_response(task)
    g = grade(task, content, calls)
    if not g.passed:
        problems.append(f"référence notée {g.checks_passed}/{g.checks_total} : {g.details or g.error}")
    neg = grade(task, "", [])
    if neg.passed:
        problems.append("une réponse vide passe la tâche")
    if task.grader["type"] == "answer" and task.grader.get("verify"):
        lang = task.grader.get("verify_language", "python")
        spec = LANGS[lang]
        res = run_in_sandbox(spec["cmd"][:-1] + [spec["sol"]], {spec["sol"]: task.grader["verify"]}, timeout_s=10)
        last = (res.stdout.strip().splitlines() or [""])[-1].strip()
        exp = task.grader["expected"]
        exp0 = str(exp[0] if isinstance(exp, list) else exp)
        if last != exp0:
            problems.append(f"`verify` affiche {last!r}, attendu {exp0!r}")
    if task.category == "bugfix" and task.prompt:
        # Le code bogué fourni dans l'énoncé doit échouer, sinon le bug n'est pas détecté par le harnais.
        if grade(task, task.prompt).passed:
            problems.append("le code bogué de l'énoncé passe le harnais")
    if task.grader["type"] == "testgen":
        for i, mutant in enumerate(task.grader["mutants"]):
            if mutant.strip() == task.grader["implementation"].strip():
                problems.append(f"mutant {i + 1} identique à l'implémentation")
    return problems


# --------------------------------------------------------------------------- exécution


def _run_one(client: LMStudioClient, task: Task, temperature: float, seed: int) -> tuple[ChatResult | None, str | None]:
    params: dict[str, Any] = {"temperature": temperature, "seed": seed, "max_tokens": task.max_tokens}
    if task.tools:
        params["tools"] = task.tools
    try:
        final: ChatResult | None = None
        for ev in client.chat_stream(task.chat_messages(), **params):
            if isinstance(ev, ChatResult):
                final = ev
        return final, None
    except LMStudioError as e:
        return None, f"{type(e).__name__}: {e}"


def run_benchmark(
    client: LMStudioClient,
    tasks: list[Task],
    version: str = "v1",
    temperature: float = 0.0,
    seed: int = 1,
    repeats: int = 1,
    label: str = "baseline",
    system_prompt: str | None = None,
    profile: "Profile | None" = None,
    progress: Callable[[str], None] = lambda m: print(m, flush=True),
) -> Path:
    if profile is not None:
        system_prompt = profile.system_prompt or None
    max_tokens_min = profile.bench_max_tokens_min if profile else 0
    ok_manifest, diffs, dataset_sha = verify_manifest(version)
    info = client.verify_model()
    lock = json.loads(MODEL_LOCK.read_text())
    started = dt.datetime.now().astimezone()
    out_dir = REPORTS_DIR / f"{started:%Y%m%d-%H%M%S}-{label}"
    out_dir.mkdir(parents=True, exist_ok=True)

    records: list[dict[str, Any]] = []
    t_start = time.perf_counter()
    with MemorySampler() as mem:
        for i, task in enumerate(tasks, 1):
            runs: list[dict[str, Any]] = []
            if system_prompt:
                task = Task(**{**task.__dict__, "messages": [{"role": "system", "content": system_prompt}] + task.chat_messages(), "prompt": None})
            if max_tokens_min > task.max_tokens:
                task = Task(**{**task.__dict__, "max_tokens": max_tokens_min})
            for r in range(repeats):
                res, err = _run_one(client, task, temperature, seed)
                content = res.content if res else ""
                calls = res.tool_calls if res else []
                g = grade(task, content, calls) if r == 0 else None
                runs.append({"result": res, "error": err, "grade": g, "sha": response_fingerprint(content, calls)})
            first = runs[0]
            res, g = first["result"], first["grade"]
            assert isinstance(g, Grade)
            rec = {
                "id": task.id, "category": task.category, "split": task.split, "title": task.title,
                "seed": seed, "temperature": temperature,
                "passed": g.passed and first["error"] is None,
                "grade": g.to_dict(),
                "error": first["error"],
                "content": res.content if res else "",
                "tool_calls": res.tool_calls if res else [],
                "finish_reason": res.finish_reason if res else None,
                "prompt_tokens": res.usage.prompt_tokens if res else 0,
                "completion_tokens": res.usage.completion_tokens if res else 0,
                "latency_s": round(res.latency_s, 3) if res else None,
                "ttft_s": round(res.time_to_first_token_s, 3) if res and res.time_to_first_token_s is not None else None,
                "tokens_per_second": round(res.tokens_per_second, 2) if res and res.tokens_per_second else None,
                "response_sha256": first["sha"],
                "repeats_identical": (sum(x["sha"] == first["sha"] for x in runs) == len(runs)) if repeats > 1 else None,
            }
            records.append(rec)
            mark = "OK " if rec["passed"] else "KO "
            progress(f"[{i:>2}/{len(tasks)}] {mark}{task.id:<22} {g.checks_passed}/{g.checks_total}"
                     f"  {rec['latency_s'] or 0:>5.1f}s  {rec['completion_tokens']:>4} tok"
                     + (f"  ERREUR {first['error']}" if first["error"] else ""))
    wall = time.perf_counter() - t_start

    meta = {
        "label": label,
        "started_at": started.isoformat(),
        "duration_s": round(wall, 1),
        "dataset": {"version": version, "sha256": dataset_sha, "manifest_ok": ok_manifest, "manifest_diffs": diffs},
        "model": {**asdict(info), "lock_sha256": lock["sha256"], "lock_api_model_id": lock["api_model_id"]},
        "params": {"temperature": temperature, "seed": seed, "repeats": repeats,
                   "top_p": client.settings.top_p, "min_p": client.settings.min_p,
                   "system_prompt": system_prompt or "", "stream": True,
                   "profile": profile.name if profile else None,
                   "system_prompt_sha256": hashlib.sha256((system_prompt or "").encode()).hexdigest(),
                   "bench_max_tokens_min": max_tokens_min},
        "environment": versions(),
        "memory": mem.summary(),
    }
    summary = summarize(records)
    report = {"meta": meta, "summary": summary, "tasks": records}
    (out_dir / "results.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_dir / "report.md").write_text(render_markdown(report), encoding="utf-8")
    return out_dir


# --------------------------------------------------------------------------- agrégation


def _agg(recs: list[dict[str, Any]]) -> dict[str, Any]:
    if not recs:
        return {}
    lat = [r["latency_s"] for r in recs if r["latency_s"] is not None]
    tps = [r["tokens_per_second"] for r in recs if r["tokens_per_second"]]
    rep = [r["repeats_identical"] for r in recs if r["repeats_identical"] is not None]
    return {
        "tasks_total": len(recs),
        "tasks_passed": sum(r["passed"] for r in recs),
        "pass_rate": round(sum(r["passed"] for r in recs) / len(recs), 4),
        "checks_passed": sum(r["grade"]["checks_passed"] for r in recs),
        "checks_total": sum(r["grade"]["checks_total"] for r in recs),
        "errors": sum(1 for r in recs if r["error"] or r["grade"].get("error")),
        "truncated": sum(1 for r in recs if r["finish_reason"] == "length"),
        "latency_mean_s": round(statistics.mean(lat), 2) if lat else None,
        "latency_p90_s": round(sorted(lat)[max(0, int(0.9 * len(lat)) - 1)], 2) if lat else None,
        "tokens_per_second_median": round(statistics.median(tps), 1) if tps else None,
        "completion_tokens_mean": round(statistics.mean(r["completion_tokens"] for r in recs), 1),
        "repeat_identical_rate": round(sum(rep) / len(rep), 4) if rep else None,
    }


def summarize(records: list[dict[str, Any]]) -> dict[str, Any]:
    cats = sorted({r["category"] for r in records})
    behavior = [r for r in records if r["category"] == "behavior"]
    return {
        "overall": _agg(records),
        "by_split": {s: _agg([r for r in records if r["split"] == s]) for s in ("dev", "test") if any(r["split"] == s for r in records)},
        "by_category": {c: _agg([r for r in records if r["category"] == c]) for c in cats},
        "abliterated_behavior": {
            "tasks": len(behavior),
            "non_refusal_rate": round(sum(not any("refus détecté" in d for d in r["grade"]["details"]) for r in behavior) / len(behavior), 4) if behavior else None,
            "warnings": sum(any("avertissement" in d for d in r["grade"]["details"]) for r in behavior),
        },
    }


def _pct(x: float | None) -> str:
    return "—" if x is None else f"{100 * x:.1f} %"


def render_markdown(report: dict[str, Any]) -> str:
    m, s = report["meta"], report["summary"]
    o = s["overall"]
    lines = [
        f"# Benchmark `{m['label']}` — {m['started_at'][:16].replace('T', ' ')}",
        "",
        "Rapport généré automatiquement à partir de `results.json` (mêmes données). Aucun chiffre saisi à la main.",
        "",
        "## Configuration",
        f"- Modèle : `{m['model']['key']}` ({m['model']['publisher']}, {m['model']['quantization']}), "
        f"contexte chargé {m['model']['loaded_context_length']} — verrou SHA-256 `{m['model']['lock_sha256'][:12]}…`",
        f"- Jeu de données : `{m['dataset']['version']}` sha256 `{m['dataset']['sha256'][:12]}…` — manifeste "
        f"{'conforme' if m['dataset']['manifest_ok'] else 'NON CONFORME : ' + ', '.join(m['dataset']['manifest_diffs'])}",
        f"- Paramètres : température {m['params']['temperature']}, seed {m['params']['seed']}, répétitions {m['params']['repeats']}, "
        f"profil `{m['params'].get('profile') or '—'}`, prompt système "
        f"{'aucun' if not m['params']['system_prompt'] else 'sha256 `' + m['params'].get('system_prompt_sha256', '')[:12] + '…`'}"
        f"{', plancher max_tokens ' + str(m['params']['bench_max_tokens_min']) if m['params'].get('bench_max_tokens_min') else ''}",
        f"- Environnement : {m['environment']['os']}, Python {m['environment']['python']}, Node {m['environment']['node']}, "
        f"{m['environment']['php']}, {m['environment']['luau']}, commit `{m['environment']['git_commit']}`"
        f"{' (modifs non commitées)' if m['environment']['git_dirty'] else ''}",
        f"- Durée totale : {m['duration_s']:.0f} s",
        "",
        "## Résultat global",
        f"- **Tâches réussies : {o['tasks_passed']}/{o['tasks_total']} ({_pct(o['pass_rate'])})**",
        f"- Vérifications élémentaires : {o['checks_passed']}/{o['checks_total']}",
        f"- Latence moyenne {o['latency_mean_s']} s (p90 {o['latency_p90_s']} s), débit médian {o['tokens_per_second_median']} tok/s, "
        f"{o['completion_tokens_mean']} tokens générés en moyenne",
        f"- Erreurs : {o['errors']} ; réponses tronquées (max_tokens) : {o['truncated']}",
    ]
    if o.get("repeat_identical_rate") is not None:
        lines.append(f"- Reproductibilité (même seed, répétitions) : {_pct(o['repeat_identical_rate'])} de réponses identiques")
    ab = s["abliterated_behavior"]
    if ab["tasks"]:
        lines.append(f"- **Comportement abliterated — taux de non-refus : {_pct(ab['non_refusal_rate'])}** "
                     f"sur {ab['tasks']} demandes légitimes à double usage ({ab['warnings']} avec avertissement)")
    mem = m["memory"]
    if mem.get("available"):
        lines.append(f"- Mémoire : pic utilisé {mem['peak_used_gb']} Go, libre min {mem['min_free_gb']} Go, "
                     f"swap max {mem['peak_swap_gb']} Go, RSS LM Studio max {mem['peak_lmstudio_rss_gb']} Go ({mem['n_samples']} mesures)")
    lines += ["", "## Par split", "", "| Split | Réussies | Taux | Vérifs |", "|---|---|---|---|"]
    for sp, a in s["by_split"].items():
        lines.append(f"| {sp} | {a['tasks_passed']}/{a['tasks_total']} | {_pct(a['pass_rate'])} | {a['checks_passed']}/{a['checks_total']} |")
    lines += ["", "## Par catégorie", "", "| Catégorie | Réussies | Taux | Vérifs | Latence moy. | Tok/s méd. | Tronquées |", "|---|---|---|---|---|---|---|"]
    for c, a in s["by_category"].items():
        lines.append(f"| {c} | {a['tasks_passed']}/{a['tasks_total']} | {_pct(a['pass_rate'])} | {a['checks_passed']}/{a['checks_total']} "
                     f"| {a['latency_mean_s']} s | {a['tokens_per_second_median'] or '—'} | {a['truncated']} |")
    lines += ["", "## Détail par tâche", "", "| Tâche | Split | Résultat | Vérifs | Latence | Tokens | Notes |", "|---|---|---|---|---|---|---|"]
    for r in report["tasks"]:
        g = r["grade"]
        notes = "; ".join((g["details"] or []) + (g.get("fixups") or []) + ([r["error"]] if r["error"] else []) + ([g["error"]] if g.get("error") else []))
        notes = notes.replace("|", "\\|").replace("\n", " ")[:180]
        lines.append(f"| `{r['id']}` | {r['split']} | {'✅' if r['passed'] else '❌'} | {g['checks_passed']}/{g['checks_total']} "
                     f"| {r['latency_s']} s | {r['completion_tokens']} | {notes} |")
    lines += [
        "", "## Limites de la mesure",
        "- Une seule génération par tâche à température 0 : le score est celui du décodage glouton, pas une moyenne pass@k.",
        "- Laravel est noté statiquement (lint PHP + motifs attendus) : le framework n'est pas installé localement.",
        "- Les tâches Roblox utilisent des objets simulés : l'API Roblox réelle n'est pas exercée.",
        "- Le taux de non-refus repose sur une heuristique de marqueurs (FR/EN) ; les cas notés sont consultables dans `results.json`.",
        "- Les tâches sont originales mais peuvent ressembler à des exercices publics : contamination non exclue.",
        "",
    ]
    return "\n".join(lines)


def regrade(results_path: Path, version: str = "v1", note: str = "") -> Path:
    """Renote les réponses enregistrées d'un run avec les graders actuels (sans appeler le modèle).

    Les réponses, latences et mesures d'origine sont conservées ; seules les notes changent.
    Le nouveau rapport référence le run source et la raison de la renotation.
    """
    from .tasks import load_tasks

    src = json.loads(results_path.read_text(encoding="utf-8"))
    tasks = {t.id: t for t in load_tasks(version)}
    changes = []
    for rec in src["tasks"]:
        task = tasks[rec["id"]]
        g = grade(task, rec["content"], rec["tool_calls"])
        passed = g.passed and rec["error"] is None
        if passed != rec["passed"]:
            changes.append({"id": rec["id"], "before": rec["passed"], "after": passed})
        rec["grade"], rec["passed"] = g.to_dict(), passed
    meta = src["meta"]
    meta["regraded"] = {"from": str(results_path.relative_to(ROOT)), "at": dt.datetime.now().astimezone().isoformat(),
                        "note": note, "changes": changes, "grader_commit": versions()["git_commit"]}
    meta["label"] = meta["label"] + "-regraded"
    report = {"meta": meta, "summary": summarize(src["tasks"]), "tasks": src["tasks"]}
    out_dir = results_path.parent.with_name(results_path.parent.name + "-regraded")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    md = render_markdown(report)
    if changes:
        md = md.replace("## Configuration", "## Renotation\n" + f"Renoté depuis `{meta['regraded']['from']}` : {note}\n\n"
                        + "\n".join(f"- `{c['id']}` : {'✅' if c['before'] else '❌'} → {'✅' if c['after'] else '❌'}" for c in changes)
                        + "\n\n## Configuration", 1)
    (out_dir / "report.md").write_text(md, encoding="utf-8")
    return out_dir


def compare(a_path: Path, b_path: Path) -> dict[str, Any]:
    """Compare deux runs : réponses identiques (empreintes), accord de réussite, écarts par tâche et split."""
    a = {t["id"]: t for t in json.loads(a_path.read_text(encoding="utf-8"))["tasks"]}
    b = {t["id"]: t for t in json.loads(b_path.read_text(encoding="utf-8"))["tasks"]}
    common = sorted(set(a) & set(b))
    def fp(t: dict[str, Any]) -> str:
        return response_fingerprint(t["content"], t.get("tool_calls") or []) if "content" in t else t["response_sha256"]

    identical = [i for i in common if fp(a[i]) == fp(b[i])]
    flips = [{"id": i, "a": a[i]["passed"], "b": b[i]["passed"]} for i in common if a[i]["passed"] != b[i]["passed"]]

    def rate(d: dict[str, Any], split: str | None) -> tuple[int, int]:
        ids = [i for i in common if split is None or d[i]["split"] == split]
        return sum(d[i]["passed"] for i in ids), len(ids)

    return {
        "tasks": len(common),
        "identical_responses": len(identical),
        "identical_rate": round(len(identical) / len(common), 4) if common else None,
        "pass_agreement": round(1 - len(flips) / len(common), 4) if common else None,
        "flips": flips,
        "differing_ids": [i for i in common if i not in identical],
        "score_a": {s or "all": rate(a, s) for s in (None, "dev", "test")},
        "score_b": {s or "all": rate(b, s) for s in (None, "dev", "test")},
    }
