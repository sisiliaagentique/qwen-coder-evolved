"""CLI minimale : `qce check`, `qce models`, `qce chat`."""
from __future__ import annotations

import argparse
import sys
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

HELP_REPL = "Commandes : /reset (vide l'historique), /stats (dernière mesure), /exit ou Ctrl-D (quitter)."


def _client(args: argparse.Namespace) -> LMStudioClient:
    s = Settings.load()
    overrides: dict[str, Any] = {}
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
    ch = sub.add_parser("chat", parents=[common], help="chat interactif ou one-shot")
    ch.add_argument("prompt", nargs="?", help="message unique (« - » = stdin) ; sans argument : mode interactif")
    ch.add_argument("--no-stream", action="store_true")
    ch.add_argument("--system", help="prompt système (défaut : aucun, neutre)")
    ch.add_argument("--temperature", type=float)
    ch.add_argument("--max-tokens", dest="max_tokens", type=int)
    ch.add_argument("--seed", type=int)
    ch.add_argument("--stats", action="store_true", help="affiche tokens, latence et débit")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    handler = {"check": cmd_check, "models": cmd_models, "chat": cmd_chat}[args.cmd]
    try:
        return handler(args)
    except LMStudioError as e:
        print(f"Erreur : {type(e).__name__}: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
