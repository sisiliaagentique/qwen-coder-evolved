"""CLI minimale : `qce check`, `qce models`, `qce chat`."""
from __future__ import annotations

import argparse
import sys
import time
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


def _color_diff(diff: str) -> str:
    if not sys.stdout.isatty():
        return diff
    out = []
    for ln in diff.splitlines():
        if ln.startswith("+") and not ln.startswith("+++"):
            out.append(f"\033[32m{ln}\033[0m")
        elif ln.startswith("-") and not ln.startswith("---"):
            out.append(f"\033[31m{ln}\033[0m")
        elif ln.startswith("@@"):
            out.append(f"\033[36m{ln}\033[0m")
        else:
            out.append(ln)
    return "\n".join(out)


def _interactive_write_approver(p: Any) -> tuple[bool, str]:
    from .tools.write import describe_proposal

    print("\n" + "─" * 72)
    print(_color_diff(describe_proposal(p)))
    print("─" * 72)
    try:
        ans = input("Appliquer ? [o]ui / [N]on / [c] refuser avec un commentaire : ").strip().lower()
    except EOFError:
        return False, ""
    if ans in {"o", "oui", "y", "yes"}:
        return True, ""
    if ans in {"c", "commentaire"}:
        try:
            return False, input("Commentaire pour le modèle : ").strip()
        except EOFError:
            return False, ""
    return False, ""


def _interactive_command_approver(argv: list[str], decision: Any) -> tuple[bool, str]:
    import shlex

    print("\n" + "─" * 72)
    print(f"Commande proposée : {shlex.join(argv)}")
    print(f"Motif de validation : {decision.reason}")
    if decision.network:
        print("⚠ Cette commande aura accès au RÉSEAU.")
    if decision.destructive:
        print("⚠ Commande DESTRUCTIVE : vérifie que tu peux perdre ce qui sera supprimé ou réécrit.")
    print("─" * 72)
    try:
        ans = input("Exécuter ? [o]ui / [N]on / [c] refuser avec un commentaire : ").strip().lower()
    except EOFError:
        return False, ""
    if ans in {"o", "oui", "y", "yes"}:
        return True, ""
    if ans in {"c", "commentaire"}:
        try:
            return False, input("Commentaire pour le modèle : ").strip()
        except EOFError:
            return False, ""
    return False, ""


def cmd_fix(args: argparse.Namespace) -> int:
    from .agent import DEFAULT_PROTECTED, AuditLog, run_fix
    from .permissions import Limits, Workspace

    c = _client(args)
    c.verify_model()
    ws = Workspace(Path(args.workspace).expanduser(), limits=Limits(max_iterations=args.max_iterations))
    protect = (args.protect or []) if args.protect is not None else DEFAULT_PROTECTED
    print(f"Workspace : {ws.root}")
    print(f"Tests : {args.test}  |  cycles max : {args.max_cycles}  |  itérations par cycle : {args.max_iterations}")
    print("Écritures : diff + TA validation ; commandes : bac à sable sans réseau, validation si risque")
    print(f"Fichiers protégés : {'motifs de test par défaut' if args.protect is None else ', '.join(protect) or 'aucun'}\n")
    audit = AuditLog(c.settings.log_dir / "agent-audit.jsonl")
    rep = run_fix(c, ws, args.test, _interactive_write_approver, _interactive_command_approver, max_cycles=args.max_cycles,
                  protected=protect, on_event=lambda e: print(e.line(), flush=True),
                  on_progress=lambda m: print(f"== {m}", flush=True), audit=audit)
    final = rep.final
    print(f"\nRésultat : {'SUCCÈS — tests verts' if rep.success else 'ÉCHEC'} (arrêt : {rep.stopped}, {len(rep.cycles)} cycle(s))")
    if final is not None:
        print(final.summary()[-3000:])
    print(f"Annulation possible : bin/qce changes list --workspace {ws.root}")
    return 0 if rep.success else 1


def cmd_agent(args: argparse.Namespace) -> int:
    from .agent import AuditLog, EditAgent, ReadOnlyAgent
    from .permissions import Limits, Workspace

    from .permissions.checkpoints import CheckpointStore

    if args.commands and not args.edit:
        print("Erreur : --commands nécessite --edit.", file=sys.stderr)
        return 2
    if args.edit and args.workspace is None:
        print("Erreur : --edit exige un --workspace explicite (dossier où l'agent pourra écrire).", file=sys.stderr)
        return 2
    c = _client(args)
    c.verify_model()
    max_it = args.max_iterations or (12 if args.edit else 8)
    ws = Workspace(Path(args.workspace or ".").expanduser(), limits=Limits(max_iterations=max_it),
                   allow_sensitive=args.allow_sensitive)
    print(ws.describe().replace("Mode : LECTURE SEULE (aucune écriture, aucune commande arbitraire)",
                                "Mode : ÉDITION — chaque écriture affichée en diff et soumise à TA validation ; aucune commande"
                                if args.edit else "Mode : LECTURE SEULE (aucune écriture, aucune commande arbitraire)"))
    if args.edit:
        print("Outils d'écriture : create_directory, create_file (sans écrasement silencieux), edit_file, insert_lines"
              + (" ; run_command (bac à sable, validation si risque)" if args.commands else ""))
        print("Annulation : bin/qce changes undo --workspace " + str(ws.root) + " --session <id>")
    else:
        print(f"Validation : {'chaque appel demandé à l’utilisateur (--ask)' if args.ask else 'automatique (outils en lecture seule)'}")
    audit = AuditLog(c.settings.log_dir / "agent-audit.jsonl")
    print(f"Journal d'audit : {audit.path} (session {audit.session})\n")

    def ask(name: str, a: dict[str, Any]) -> bool:
        shown = ", ".join(f"{k}={v!r}" for k, v in a.items())
        try:
            return input(f"Autoriser {name}({shown}) ? [o/N] ").strip().lower() in {"o", "oui", "y", "yes"}
        except EOFError:
            return False

    question = sys.stdin.read() if args.question == "-" else args.question
    memory = None
    if not args.no_memory:
        from .memory import MemoryStore

        memory = MemoryStore(ws.root)
        n = len(memory.list(limit=100_000))
        print(f"Mémoire du projet : {n} souvenir(s) — l'agent peut proposer d'en ajouter (validation requise) ; --no-memory pour désactiver")
    from .rag import RagIndex

    rag = RagIndex(ws, embedder=c.embed)
    if rag.stats()["chunks"] == 0:
        rag.close()
        rag = None
        print("Index RAG : absent (bin/qce index build --workspace … pour activer codebase_search)\n")
    else:
        print(f"Index RAG : {rag.stats()['chunks']} morceaux — outil codebase_search disponible\n")
    agent: ReadOnlyAgent
    if args.edit:
        from .tools.executor import Executor

        store = CheckpointStore(ws.root)
        agent = EditAgent(c, ws, write_approver=_interactive_write_approver, on_event=lambda e: print(e.line(), flush=True),
                          audit=audit, temperature=args.temperature, seed=args.seed, store=store,
                          executor=Executor(ws, store=store) if args.commands else None,
                          command_approver=_interactive_command_approver if args.commands else None,
                          memory=memory, memory_approver=_interactive_memory_approver if memory else None, rag=rag)
        print(f"Session de changements : {agent.store.session}\n")
    else:
        agent = ReadOnlyAgent(c, ws, approver=ask if args.ask else None, on_event=lambda e: print(e.line(), flush=True),
                              audit=audit, temperature=args.temperature, seed=args.seed, memory=memory,
                              memory_approver=_interactive_memory_approver if memory else None, rag=rag)
    t0 = time.perf_counter()
    res = agent.run(question)
    print("\n" + res.answer)
    print(f"\n[{res.iterations} itération(s), {len(res.events)} appel(s) d'outil, arrêt : {res.stopped}, "
          f"{res.prompt_tokens}+{res.completion_tokens} tokens, {time.perf_counter() - t0:.1f} s]", file=sys.stderr)
    return 0


def cmd_changes(args: argparse.Namespace) -> int:
    from .permissions.checkpoints import CheckpointStore

    store = CheckpointStore(Path(args.workspace).expanduser())
    changes = store.changes()
    if args.changes_cmd == "list":
        if not changes:
            print("Aucun changement enregistré pour ce workspace.")
            return 0
        for sess in store.sessions():
            items = [c for c in changes if c.session == sess]
            print(f"Session {sess} — {sum(not c.undone for c in items)}/{len(items)} actif(s)")
            for c in items:
                print(f"  {c.id}  {'annulé ' if c.undone else 'actif  '} {c.op:<9} {c.path}  ({c.ts})")
        return 0
    if args.last:
        targets = [c for c in changes if not c.undone][-1:]
    elif args.session:
        targets = [c for c in changes if c.session == args.session and not c.undone]
    else:
        targets = [c for c in changes if c.id in (args.change or []) and not c.undone]
    if not targets:
        print("Rien à annuler.")
        return 0
    print("Changements à annuler (du plus récent au plus ancien) :")
    for c in reversed(targets):
        action = ("supprimer le dossier vide" if c.op == "mkdir" else "supprimer le fichier créé" if c.op == "create"
                  else "restaurer la version précédente")
        print(f"  {c.id}  {c.path} → {action}")
    if not args.yes:
        try:
            if input("Confirmer l'annulation ? [o/N] ").strip().lower() not in {"o", "oui", "y", "yes"}:
                print("Annulation abandonnée.")
                return 1
        except EOFError:
            return 1
    rep = store.undo([c.id for c in targets], force=args.force)
    for r in rep.reverted:
        print(f"  ✔ annulé : {r}")
    for r in rep.conflicts:
        print(f"  ✖ conflit : {r}")
    for r in rep.skipped:
        print(f"  – {r}")
    return 0 if not rep.conflicts else 4


def _confirm(question: str) -> bool:
    try:
        return input(f"{question} [o/N] ").strip().lower() in {"o", "oui", "y", "yes"}
    except EOFError:
        return False


def _interactive_memory_approver(kind: str, content: str) -> tuple[bool, str]:
    print("\n" + "─" * 72)
    print(f"Le modèle propose de mémoriser ({kind}) :\n  {content}")
    print("─" * 72)
    try:
        ans = input("Mémoriser ? [o]ui / [N]on / [c] refuser avec un commentaire : ").strip().lower()
    except EOFError:
        return False, ""
    if ans in {"o", "oui", "y", "yes"}:
        return True, ""
    if ans in {"c", "commentaire"}:
        try:
            return False, input("Commentaire pour le modèle : ").strip()
        except EOFError:
            return False, ""
    return False, ""


def cmd_memory(args: argparse.Namespace) -> int:
    import json as _json

    from .memory import MemError, MemoryStore, parse_ttl

    store = MemoryStore(Path(args.workspace).expanduser())
    sub = args.memory_cmd
    try:
        if sub in {"list", "ls"}:
            items = store.list(kind=args.kind, status=args.status)
            print("\n".join(m.line() for m in items) or "Mémoire vide.")
            print(f"({len(items)} souvenir(s) — base : {store.path})", file=sys.stderr)
        elif sub == "show":
            m = store.get(args.id)
            for k, v in m.__dict__.items():
                print(f"{k:<11} {v}")
        elif sub == "search":
            hits = store.search(args.query, limit=args.limit, kind=args.kind)
            print("\n".join(m.line() for m in hits) or "Aucun souvenir correspondant.")
        elif sub == "add":
            m, created = store.add(args.kind, args.content, source="user", provenance="qce memory add (CLI)",
                                   tags=args.tags or "", ttl_days=parse_ttl(args.ttl), pinned=args.pin)
            print(("Ajouté : " if created else "Déjà connu (rafraîchi) : ") + m.line())
        elif sub == "edit":
            m = store.update(args.id, content=args.content, tags=args.tags, status=args.status, kind=args.kind,
                             pinned=True if args.pin else False if args.unpin else None, ttl_days=parse_ttl(args.ttl))
            print("Modifié : " + m.line())
        elif sub in {"delete", "rm"}:
            m = store.get(args.id)
            print(m.line())
            if not args.yes and not _confirm("Supprimer définitivement ce souvenir ?"):
                print("Abandon.")
                return 1
            store.delete(args.id)
            print(f"Supprimé (#{args.id}) ; fichier compacté, aucune trace conservée.")
        elif sub == "clear":
            n = len(store.list(kind=args.kind, limit=100_000))
            if not args.yes and not _confirm(f"Effacer définitivement {n} souvenir(s){' de type ' + args.kind if args.kind else ''} ?"):
                print("Abandon.")
                return 1
            print(f"{store.clear(args.kind)} souvenir(s) effacé(s) ; fichier compacté.")
        elif sub == "export":
            text = store.export_markdown() if args.format == "md" else _json.dumps(store.export(), indent=2, ensure_ascii=False)
            if args.output:
                out = Path(args.output).expanduser()
                if out.exists() and not args.yes and not _confirm(f"{out} existe : l'écraser ?"):
                    return 1
                out.write_text(text + "\n", encoding="utf-8")
                print(f"Exporté : {out}")
            else:
                print(text)
        elif sub == "import":
            added, dup, refused = store.import_(_json.loads(Path(args.file).expanduser().read_text(encoding="utf-8")))
            print(f"Importés : {added} ; doublons : {dup} ; refusés (secrets ou invalides) : {refused}")
        elif sub == "purge":
            print(f"{store.purge_expired()} souvenir(s) expiré(s) supprimé(s).")
        elif sub == "log":
            for r in reversed(store.log(args.limit)):
                print(f"{r['ts']}  {r['action']:<13} {('#' + str(r['memory_id'])) if r['memory_id'] else '':<6} {r['details']}")
    except MemError as e:
        print(f"Erreur : {e}", file=sys.stderr)
        return 2
    finally:
        store.close()
    return 0


def _rag_index(args: argparse.Namespace, need_client: bool = True) -> tuple[Any, Any]:
    from .permissions import Workspace
    from .rag import RagIndex

    c = _client(args) if need_client else None
    ws = Workspace(Path(args.workspace).expanduser())
    return RagIndex(ws, embedder=c.embed if c else None, exclude=getattr(args, "exclude", None) or []), c


def cmd_index(args: argparse.Namespace) -> int:
    building = args.index_cmd in {"build", "update"}
    idx, _ = _rag_index(args, need_client=building and not args.lexical_only)
    try:
        if args.index_cmd in {"build", "update"}:
            print(f"Indexation de {idx.ws.root} (fichiers autorisés seulement ; secrets masqués) → {idx.path}")
            st = idx.update(progress=lambda m: print("  " + m, flush=True), embed=not args.lexical_only)
            print(f"{st.files_indexed} fichier(s) indexé(s), {st.files_unchanged} inchangé(s), {st.files_removed} retiré(s), "
                  f"{st.files_skipped} ignoré(s) ; {st.chunks_added} morceaux ; {st.secrets_masked} secret(s) masqué(s) ; "
                  f"{st.injections_flagged} passage(s) d'aspect injonctif signalé(s) ; {st.duration_s:.1f} s")
        elif args.index_cmd == "status":
            for k, v in idx.stats().items():
                print(f"{k:<18} {v}")
        elif args.index_cmd == "clear":
            if not args.yes and not _confirm(f"Effacer l'index de {idx.ws.root} ?"):
                return 1
            idx.clear()
            print("Index effacé.")
    finally:
        idx.close()
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    idx, _ = _rag_index(args, need_client=args.mode != "lexical")
    try:
        for i, h in enumerate(idx.search(args.query, k=args.k, mode=args.mode), 1):
            first = next((ln for ln in h.text.splitlines() if ln.strip()), "")[:100]
            print(f"{i}. {h.cite}  ({h.lang}{', ' + h.symbol if h.symbol else ''})  score={h.score:.4f}"
                  f"{'  ⚠ injonctif' if h.injection else ''}\n     {first}")
    finally:
        idx.close()
    return 0


def cmd_ask(args: argparse.Namespace) -> int:
    from .rag import ask

    idx, c = _rag_index(args)
    try:
        if not args.no_rag and idx.stats()["chunks"] == 0:
            print("Index vide : lance d'abord « bin/qce index build --workspace … ».", file=sys.stderr)
            return 2
        a = ask(c, None if args.no_rag else idx, args.question, k=args.k)
        print(a.answer)
        if a.sources:
            print("\nSources consultées :")
            for i, h in enumerate(a.sources, 1):
                print(f"  [S{i}] {h.cite}")
        print(f"\n[{a.prompt_tokens}+{a.completion_tokens} tokens, recherche {a.retrieval_s:.2f} s, "
              f"génération {a.generation_s:.1f} s]", file=sys.stderr)
    finally:
        idx.close()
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
    ag = sub.add_parser("agent", parents=[common], help="agent en lecture seule sur un projet (lister, lire, chercher, Git)")
    ag.add_argument("question", help="question sur le projet (« - » = stdin)")
    ag.add_argument("--workspace", default=None, help="racine du projet autorisé (défaut : dossier courant ; obligatoire avec --edit)")
    ag.add_argument("--edit", action="store_true", help="mode édition : propose des écritures, chacune validée par toi")
    ag.add_argument("--no-memory", action="store_true", help="n'utilise pas la mémoire persistante du projet")
    ag.add_argument("--commands", action="store_true", help="avec --edit : autorise run_command (bac à sable, validation si risque)")
    ix = sub.add_parser("index", help="index RAG local du projet (build | update | status | clear)")
    isub = ix.add_subparsers(dest="index_cmd", required=True)
    ixws = argparse.ArgumentParser(add_help=False)
    ixws.add_argument("--workspace", default=".")
    ixws.add_argument("--exclude", action="append", help="motif glob supplémentaire à ignorer (répétable)")
    for name, h in (("build", "construit l'index (incrémental)"), ("update", "met à jour l'index (incrémental)")):
        b = isub.add_parser(name, parents=[ixws, common], help=h)
        b.add_argument("--lexical-only", action="store_true", help="sans embeddings (recherche lexicale seulement)")
    isub.add_parser("status", parents=[ixws], help="statistiques de l'index")
    icl = isub.add_parser("clear", parents=[ixws], help="efface l'index")
    icl.add_argument("--yes", action="store_true")
    se = sub.add_parser("search", parents=[common], help="recherche dans l'index (hybride par défaut)")
    se.add_argument("query")
    se.add_argument("--workspace", default=".")
    se.add_argument("--k", type=int, default=8)
    se.add_argument("--mode", choices=["hybrid", "lexical", "vector"], default="hybrid")
    ak = sub.add_parser("ask", parents=[common], help="question sur le code, réponse sourcée (RAG)")
    ak.add_argument("question")
    ak.add_argument("--workspace", default=".")
    ak.add_argument("--k", type=int, default=6)
    ak.add_argument("--no-rag", action="store_true", help="répond sans index (comparaison)")
    me = sub.add_parser("memory", help="mémoire persistante du projet (consulter, éditer, exporter, effacer)")
    msub = me.add_subparsers(dest="memory_cmd", required=True)
    wsarg = argparse.ArgumentParser(add_help=False)
    wsarg.add_argument("--workspace", default=".", help="projet concerné (défaut : dossier courant)")
    kinds = ["preference", "decision", "task", "summary", "fact"]
    m_ls = msub.add_parser("list", parents=[wsarg], help="liste les souvenirs")
    m_ls.add_argument("--kind", choices=kinds)
    m_ls.add_argument("--status", choices=["active", "done"])
    m_sh = msub.add_parser("show", parents=[wsarg], help="détail d'un souvenir (provenance, dates)")
    m_sh.add_argument("id", type=int)
    m_se = msub.add_parser("search", parents=[wsarg], help="recherche plein texte")
    m_se.add_argument("query")
    m_se.add_argument("--kind", choices=kinds)
    m_se.add_argument("--limit", type=int, default=10)
    m_add = msub.add_parser("add", parents=[wsarg], help="ajoute un souvenir (les secrets sont refusés)")
    m_add.add_argument("content")
    m_add.add_argument("--kind", choices=kinds, default="fact")
    m_add.add_argument("--tags")
    m_add.add_argument("--ttl", help="durée de vie : 7d, 12h, never (défaut : selon le type)")
    m_add.add_argument("--pin", action="store_true")
    m_ed = msub.add_parser("edit", parents=[wsarg], help="modifie un souvenir")
    m_ed.add_argument("id", type=int)
    m_ed.add_argument("--content")
    m_ed.add_argument("--kind", choices=kinds)
    m_ed.add_argument("--tags")
    m_ed.add_argument("--status", choices=["active", "done"])
    m_ed.add_argument("--ttl")
    m_ed.add_argument("--pin", action="store_true")
    m_ed.add_argument("--unpin", action="store_true")
    m_del = msub.add_parser("delete", parents=[wsarg], help="supprime définitivement un souvenir")
    m_del.add_argument("id", type=int)
    m_del.add_argument("--yes", action="store_true")
    m_cl = msub.add_parser("clear", parents=[wsarg], help="efface toute la mémoire (ou un type)")
    m_cl.add_argument("--kind", choices=kinds)
    m_cl.add_argument("--yes", action="store_true")
    m_ex = msub.add_parser("export", parents=[wsarg], help="exporte la mémoire (JSON ou Markdown)")
    m_ex.add_argument("--format", choices=["json", "md"], default="json")
    m_ex.add_argument("--output")
    m_ex.add_argument("--yes", action="store_true")
    m_im = msub.add_parser("import", parents=[wsarg], help="importe un export JSON (provenance « import »)")
    m_im.add_argument("file")
    msub.add_parser("purge", parents=[wsarg], help="supprime les souvenirs expirés")
    m_lg = msub.add_parser("log", parents=[wsarg], help="journal des opérations (sans contenu)")
    m_lg.add_argument("--limit", type=int, default=50)
    fx = sub.add_parser("fix", parents=[common], help="cycle borné : tests → correction (validée) → tests")
    fx.add_argument("--workspace", required=True)
    fx.add_argument("--test", required=True, help="commande de test, ex. « python3 -m unittest » ou « cargo test »")
    fx.add_argument("--max-cycles", type=int, default=3)
    fx.add_argument("--max-iterations", type=int, default=10, help="itérations de l'agent par cycle")
    fx.add_argument("--protect", action="append", help="motif glob protégé en écriture (répétable ; défaut : fichiers de test)")
    ag.add_argument("--ask", action="store_true", help="demander une validation avant chaque appel d'outil")
    ag.add_argument("--max-iterations", type=int, default=None, help="défaut : 8 (lecture), 12 (édition)")
    ag.add_argument("--temperature", type=float, default=0.0)
    ag.add_argument("--seed", type=int, default=1)
    ch2 = sub.add_parser("changes", help="historique et annulation des écritures de l'agent")
    csub = ch2.add_subparsers(dest="changes_cmd", required=True)
    cl = csub.add_parser("list", help="liste les sessions et changements d'un workspace")
    cl.add_argument("--workspace", required=True)
    cu = csub.add_parser("undo", help="annule des changements (vérifie d'abord l'absence de conflit)")
    cu.add_argument("--workspace", required=True)
    g = cu.add_mutually_exclusive_group(required=True)
    g.add_argument("--last", action="store_true", help="dernier changement actif")
    g.add_argument("--session", help="tous les changements actifs d'une session")
    g.add_argument("--change", action="append", help="identifiant de changement (répétable)")
    cu.add_argument("--force", action="store_true", help="écrase même si le fichier a été modifié depuis")
    cu.add_argument("--yes", action="store_true", help="ne pas demander de confirmation")
    ag.add_argument("--allow-sensitive", action="store_true", help="autorise la lecture des fichiers sensibles (.env, clés) — déconseillé")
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
    handler = {"check": cmd_check, "models": cmd_models, "chat": cmd_chat, "bench": cmd_bench, "profiles": cmd_profiles, "agent": cmd_agent, "changes": cmd_changes, "fix": cmd_fix, "memory": cmd_memory, "index": cmd_index,
               "search": cmd_search, "ask": cmd_ask}[args.cmd]
    try:
        return handler(args)
    except LMStudioError as e:
        print(f"Erreur : {type(e).__name__}: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
