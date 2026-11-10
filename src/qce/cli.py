"""CLI minimale : `qce check`, `qce models`, `qce chat`."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from dataclasses import replace
from typing import Any

from . import __version__
from .config import ModelLock, Settings
from .lmstudio import (
    ChatResult,
    LMStudioClient,
    LMStudioError,
    StreamDelta,
)
from .logging_setup import setup_logging
from .profiles import get_profile, load_profiles

HELP_REPL = "Commandes : /reset (vide l'historique), /stats (dernière mesure), /exit ou Ctrl-D (quitter)."


def _client(args: argparse.Namespace) -> LMStudioClient:
    s = Settings.load()
    overrides: dict[str, Any] = {}
    prof_name = getattr(args, "profile", None)
    # En chat : profil demandé, sinon profil par défaut de config/profiles.toml,
    # sauf si un prompt système est déjà imposé via QCE_SYSTEM_PROMPT.
    if getattr(args, "cmd", "") == "chat" and (prof_name is not None or not s.system_prompt):
        prof = get_profile(prof_name)
        overrides.update(system_prompt=prof.system_prompt, temperature=prof.temperature, top_p=prof.top_p,
                         min_p=prof.min_p, max_tokens=prof.max_tokens)
    for name in ("model", "temperature", "max_tokens"):
        val = getattr(args, name, None)
        if val is not None:
            overrides[name] = val
    if getattr(args, "system", None) is not None:
        overrides["system_prompt"] = args.system
    if overrides:
        s = replace(s, **overrides)
    setup_logging(s.log_dir, s.log_level, verbose=getattr(args, "verbose", False))
    return LMStudioClient(s, lock=ModelLock.load(), enforce_lock=not getattr(args, "allow_other_model", False))


def _fmt_stats(r: ChatResult) -> str:
    tps = f"{r.tokens_per_second:.1f} tok/s" if r.tokens_per_second else "tok/s n/d"
    ttft = f", 1er token {r.time_to_first_token_s:.2f}s" if r.time_to_first_token_s is not None else ""
    drop = f", {r.dropped_messages} msg tronqué(s)" if r.dropped_messages else ""
    return (f"[{r.usage.prompt_tokens}+{r.usage.completion_tokens} tokens, {r.latency_s:.2f}s{ttft}, "
            f"{tps}, fin={r.finish_reason}{drop}]")


# --------------------------------------------------------------------------- commandes


def cmd_check(args: argparse.Namespace) -> int:
    c = _client(args)
    ep = c.detect_endpoints()
    print(f"Serveur        : {c.settings.base_url} (local={c.settings.is_local()})")
    print(f"OpenAI-compat. : {'oui' if ep.openai else 'non'}")
    print(f"REST LM Studio : {ep.lmstudio_rest or 'non'}")
    print(f"Anthropic      : {'oui' if ep.anthropic else 'non'}")
    print(f"Modèles        : {', '.join(ep.models) or '-'}")
    info = c.verify_model()
    lock = "vérifié" if c.enforce_lock else "NON vérifié (--allow-other-model)"
    print(f"Modèle         : {info.key} [{info.publisher}, {info.quantization}] verrou abliterated {lock}")
    print(f"Contexte       : {info.loaded_context_length} chargé / {info.max_context_length} max"
          f" ; chargé={'oui' if info.loaded else 'non (JIT)'}")
    r = c.chat([{"role": "user", "content": "Réponds uniquement : OK"}], temperature=0, max_tokens=8, seed=1)
    print(f"Échange test   : {r.content.strip()!r} {_fmt_stats(r)}")
    return 0


def cmd_profiles(args: argparse.Namespace) -> int:
    default, profiles = load_profiles()
    for name, p in profiles.items():
        mark = "*" if name == default else " "
        print(f"{mark} {name:<16} T={p.temperature:<4} max={p.max_tokens:<5} {p.description}")
    print("(* = profil par défaut)")
    return 0


def cmd_models(args: argparse.Namespace) -> int:
    c = _client(args)
    for m in c.list_models():
        print(m)
    return 0


def _ask(c: LMStudioClient, history: list[dict[str, str]], stream: bool, seed: int | None) -> ChatResult:
    params: dict[str, Any] = {"seed": seed} if seed is not None else {}
    if not stream:
        r = c.chat(history, **params)
        print(r.content, flush=True)
        return r
    result: ChatResult | None = None
    try:
        for ev in c.chat_stream(history, **params):
            if isinstance(ev, StreamDelta):
                sys.stdout.write(ev.text)
                sys.stdout.flush()
            else:
                result = ev
    except KeyboardInterrupt:
        print("\n[génération interrompue]", flush=True)
        raise
    print(flush=True)
    assert result is not None
    return result


def cmd_chat(args: argparse.Namespace) -> int:
    c = _client(args)
    c.verify_model()
    stream = not args.no_stream
    base: list[dict[str, str]] = []
    if c.settings.system_prompt:
        base.append({"role": "system", "content": c.settings.system_prompt})

    prompt = args.prompt
    if prompt == "-":
        prompt = sys.stdin.read()
    if prompt:  # mode one-shot
        r = _ask(c, base + [{"role": "user", "content": prompt}], stream, args.seed)
        if args.stats:
            print(_fmt_stats(r), file=sys.stderr)
        return 0

    info = c.model_info()
    print(f"qce {__version__} — {info.key} ({info.quantization}, ctx {info.loaded_context_length}). {HELP_REPL}")
    history = list(base)
    last: ChatResult | None = None
    while True:
        try:
            line = input("\n› ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not line:
            continue
        if line in {"/exit", "/quit"}:
            return 0
        if line == "/reset":
            history = list(base)
            print("[historique vidé]")
            continue
        if line == "/stats":
            print(_fmt_stats(last) if last else "[aucune mesure]")
            continue
        if line == "/help":
            print(HELP_REPL)
            continue
        history.append({"role": "user", "content": line})
        try:
            last = _ask(c, history, stream, args.seed)
        except KeyboardInterrupt:
            history.pop()
            continue
        except LMStudioError as e:
            history.pop()
            print(f"[erreur] {e}", file=sys.stderr)
            continue
        history.append({"role": "assistant", "content": last.content})
        if args.stats:
            print(_fmt_stats(last), file=sys.stderr)


# --------------------------------------------------------------------------- entrée


def cmd_bench(args: argparse.Namespace) -> int:
    from .evaluation import tasks as T
    from .evaluation.runner import run_benchmark, validate_task

    if args.bench_cmd == "regrade":
        from .evaluation.runner import regrade

        out = regrade(Path(args.results).resolve(), version=args.version, note=args.note)
        print(f"Rapport renoté : {out / 'report.md'}")
        return 0
    if args.bench_cmd == "compare":
        import json as _json

        from .evaluation.runner import compare

        res = compare(Path(args.a).resolve(), Path(args.b).resolve())
        print(_json.dumps(res, indent=2, ensure_ascii=False))
        return 0
    if args.bench_cmd == "freeze":
        m = T.freeze(args.version)
        print(f"Manifeste gelé : {m['dataset_sha256']} ({m['counts']})")
        return 0
    selected = T.load_tasks(args.version, split=args.split, categories=args.category, ids=args.id)
    if args.bench_cmd == "list":
        for t in selected:
            print(f"{t.id:<24} {t.split:<5} {t.category:<12} {t.title}")
        print(f"{len(selected)} tâche(s)")
        return 0
    if args.bench_cmd == "validate":
        bad = 0
        for t in selected:
            problems = validate_task(t)
            print(f"{'OK ' if not problems else 'KO '} {t.id}" + ("" if not problems else "  → " + " | ".join(problems)))
            bad += bool(problems)
        print(f"{len(selected) - bad}/{len(selected)} tâche(s) valides")
        return 1 if bad else 0
    # run
    ok, diffs, _ = T.verify_manifest(args.version)
    if not ok and not args.allow_modified:
        print("Jeu de tâches modifié depuis le gel : " + ", ".join(diffs), file=sys.stderr)
        print("Relance `qce bench freeze` si c'est voulu, ou passe --allow-modified.", file=sys.stderr)
        return 3
    c = _client(args)
    out = run_benchmark(c, selected, version=args.version, temperature=args.temperature, seed=args.seed,
                        repeats=args.repeats, label=args.label, system_prompt=args.system,
                        profile=get_profile(args.profile) if args.profile else None)
    print(f"\nRapports : {out / 'report.md'}\n           {out / 'results.json'}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="qce", description="Qwen Coder Evolved (local, LM Studio)")
    p.add_argument("--version", action="version", version=f"qce {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-v", "--verbose", action="store_true", help="logs détaillés sur stderr")
    common.add_argument("--model", help="identifiant du modèle (défaut : .env)")
    common.add_argument("--allow-other-model", action="store_true",
                        help="désactive le verrou du modèle abliterated (déconseillé)")

    sub.add_parser("check", parents=[common], help="teste la connexion, les endpoints et le modèle")
    sub.add_parser("models", parents=[common], help="liste les modèles exposés")
    sub.add_parser("profiles", help="liste les profils disponibles")
    ch = sub.add_parser("chat", parents=[common], help="chat interactif ou one-shot")
    ch.add_argument("prompt", nargs="?", help="message unique (« - » = stdin) ; sans argument : mode interactif")
    ch.add_argument("--no-stream", action="store_true")
    ch.add_argument("--profile", help="profil de config/profiles.toml (code, debug, review, documentation, none)")
    ch.add_argument("--system", help="prompt système (prioritaire sur le profil)")
    ch.add_argument("--temperature", type=float)
    ch.add_argument("--max-tokens", dest="max_tokens", type=int)
    ch.add_argument("--seed", type=int)
    ch.add_argument("--stats", action="store_true", help="affiche tokens, latence et débit")

    b = sub.add_parser("bench", help="benchmark reproductible (list | validate | freeze | run)")
    bsub = b.add_subparsers(dest="bench_cmd", required=True)
    sel = argparse.ArgumentParser(add_help=False)
    sel.add_argument("--version", default="v1", help="version du jeu de tâches")
    sel.add_argument("--split", default="all", choices=["all", "dev", "test"])
    sel.add_argument("--category", action="append", help="filtrer par catégorie (répétable)")
    sel.add_argument("--id", action="append", help="filtrer par id (répétable)")
    bsub.add_parser("list", parents=[sel], help="liste les tâches")
    bsub.add_parser("validate", parents=[sel], help="vérifie chaque tâche avec sa solution de référence (sans modèle)")
    bsub.add_parser("freeze", parents=[sel], help="gèle le jeu de tâches (manifeste SHA-256)")
    cp = bsub.add_parser("compare", help="compare deux results.json (reproductibilité, avant/après)")
    cp.add_argument("a")
    cp.add_argument("b")
    rg = bsub.add_parser("regrade", parents=[sel], help="renote un results.json existant avec les graders actuels")
    rg.add_argument("results", help="chemin du results.json à renoter")
    rg.add_argument("--note", default="", help="raison de la renotation (consignée dans le rapport)")
    r = bsub.add_parser("run", parents=[sel, common], help="exécute le benchmark contre LM Studio")
    r.add_argument("--temperature", type=float, default=0.0)
    r.add_argument("--seed", type=int, default=1)
    r.add_argument("--repeats", type=int, default=1, help="répétitions à seed identique (mesure de reproductibilité)")
    r.add_argument("--label", default="baseline")
    r.add_argument("--system", help="prompt système brut (défaut : aucun)")
    r.add_argument("--profile", help="profil de config/profiles.toml (prioritaire sur --system)")
    r.add_argument("--allow-modified", action="store_true", help="autorise un jeu de tâches modifié depuis le gel")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    handler = {"check": cmd_check, "models": cmd_models, "chat": cmd_chat, "bench": cmd_bench, "profiles": cmd_profiles}[args.cmd]
    try:
        return handler(args)
    except LMStudioError as e:
        print(f"Erreur : {type(e).__name__}: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
