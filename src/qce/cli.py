"""Minimal CLI: `qce check`, `qce models`, `qce chat`."""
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

HELP_REPL = "Commands: /reset (clear the history), /stats (last measurement), /exit or Ctrl-D (quit)."


def _client(args: argparse.Namespace) -> LMStudioClient:
    s = Settings.load()
    overrides: dict[str, Any] = {}
    prof_name = getattr(args, "profile", None)
    # In chat: requested profile, otherwise the default profile from config/profiles.toml,
    # unless a system prompt is already forced through QCE_SYSTEM_PROMPT.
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
    tps = f"{r.tokens_per_second:.1f} tok/s" if r.tokens_per_second else "tok/s n/a"
    ttft = f", 1st token {r.time_to_first_token_s:.2f}s" if r.time_to_first_token_s is not None else ""
    drop = f", {r.dropped_messages} msg truncated" if r.dropped_messages else ""
    return (f"[{r.usage.prompt_tokens}+{r.usage.completion_tokens} tokens, {r.latency_s:.2f}s{ttft}, "
            f"{tps}, finish={r.finish_reason}{drop}]")


# --------------------------------------------------------------------------- commands


def cmd_check(args: argparse.Namespace) -> int:
    c = _client(args)
    ep = c.detect_endpoints()
    print(f"Server         : {c.settings.base_url} (local={c.settings.is_local()})")
    print(f"OpenAI-compat. : {'yes' if ep.openai else 'no'}")
    print(f"LM Studio REST : {ep.lmstudio_rest or 'no'}")
    print(f"Anthropic      : {'yes' if ep.anthropic else 'no'}")
    print(f"Models         : {', '.join(ep.models) or '-'}")
    info = c.verify_model()
    lock = "verified" if c.enforce_lock else "NOT verified (--allow-other-model)"
    print(f"Model          : {info.key} [{info.publisher}, {info.quantization}] abliterated lock {lock}")
    print(f"Context        : {info.loaded_context_length} loaded / {info.max_context_length} max"
          f"; loaded={'yes' if info.loaded else 'no (JIT)'}")
    r = c.chat([{"role": "user", "content": "Reply with only: OK"}], temperature=0, max_tokens=8, seed=1)
    print(f"Test exchange  : {r.content.strip()!r} {_fmt_stats(r)}")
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
        ans = input("Apply? [y]es / [N]o / [c] deny with a comment: ").strip().lower()
    except EOFError:
        return False, ""
    if ans in {"o", "oui", "y", "yes"}:
        return True, ""
    if ans in {"c", "comment", "commentaire"}:
        try:
            return False, input("Comment for the model: ").strip()
        except EOFError:
            return False, ""
    return False, ""


def _interactive_command_approver(argv: list[str], decision: Any) -> tuple[bool, str]:
    import shlex

    print("\n" + "─" * 72)
    print(f"Proposed command: {shlex.join(argv)}")
    print(f"Approval reason: {decision.reason}")
    if decision.network:
        print("⚠ This command will have NETWORK access.")
    if decision.destructive:
        print("⚠ DESTRUCTIVE command: make sure you can afford to lose what will be deleted or overwritten.")
    print("─" * 72)
    try:
        ans = input("Run? [y]es / [N]o / [c] deny with a comment: ").strip().lower()
    except EOFError:
        return False, ""
    if ans in {"o", "oui", "y", "yes"}:
        return True, ""
    if ans in {"c", "comment", "commentaire"}:
        try:
            return False, input("Comment for the model: ").strip()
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
    print(f"Workspace: {ws.root}")
    print(f"Tests: {args.test}  |  max cycles: {args.max_cycles}  |  iterations per cycle: {args.max_iterations}")
    print("Writes: diff + YOUR approval; commands: sandbox without network, approval when risky")
    print(f"Protected files: {'default test patterns' if args.protect is None else ', '.join(protect) or 'none'}\n")
    audit = AuditLog(c.settings.log_dir / "agent-audit.jsonl")
    rep = run_fix(c, ws, args.test, _interactive_write_approver, _interactive_command_approver, max_cycles=args.max_cycles,
                  protected=protect, on_event=lambda e: print(e.line(), flush=True),
                  on_progress=lambda m: print(f"== {m}", flush=True), audit=audit)
    final = rep.final
    print(f"\nResult: {'SUCCESS — tests passing' if rep.success else 'FAILURE'} (stop: {rep.stopped}, {len(rep.cycles)} cycle(s))")
    if final is not None:
        print(final.summary()[-3000:])
    print(f"Undo available: bin/qce changes list --workspace {ws.root}")
    return 0 if rep.success else 1


def cmd_agent(args: argparse.Namespace) -> int:
    from .agent import AuditLog, EditAgent, ReadOnlyAgent
    from .permissions import Limits, Workspace

    from .permissions.checkpoints import CheckpointStore

    if args.commands and not args.edit:
        print("Error: --commands requires --edit.", file=sys.stderr)
        return 2
    if args.edit and args.workspace is None:
        print("Error: --edit requires an explicit --workspace (folder the agent may write to).", file=sys.stderr)
        return 2
    c = _client(args)
    c.verify_model()
    max_it = args.max_iterations or (12 if args.edit else 8)
    ws = Workspace(Path(args.workspace or ".").expanduser(), limits=Limits(max_iterations=max_it),
                   allow_sensitive=args.allow_sensitive)
    print(ws.describe().replace("Mode: READ-ONLY (no writes, no arbitrary commands)",
                                "Mode: EDIT — every write shown as a diff and submitted for YOUR approval; no commands"
                                if args.edit else "Mode: READ-ONLY (no writes, no arbitrary commands)"))
    if args.edit:
        print("Write tools: create_directory, create_file (no silent overwrite), edit_file, insert_lines"
              + ("; run_command (sandbox, approval when risky)" if args.commands else ""))
        print("Undo: bin/qce changes undo --workspace " + str(ws.root) + " --session <id>")
    else:
        print(f"Approval: {'every call asked to the user (--ask)' if args.ask else 'automatic (read-only tools)'}")
    audit = AuditLog(c.settings.log_dir / "agent-audit.jsonl")
    print(f"Audit log: {audit.path} (session {audit.session})\n")

    def ask(name: str, a: dict[str, Any]) -> bool:
        shown = ", ".join(f"{k}={v!r}" for k, v in a.items())
        try:
            return input(f"Allow {name}({shown})? [y/N] ").strip().lower() in {"o", "oui", "y", "yes"}
        except EOFError:
            return False

    question = sys.stdin.read() if args.question == "-" else args.question
    memory = None
    if not args.no_memory:
        from .memory import MemoryStore

        memory = MemoryStore(ws.root)
        n = len(memory.list(limit=100_000))
        print(f"Project memory: {n} memory item(s) — the agent may propose new ones (approval required); --no-memory to turn off")
    from .rag import RagIndex

    rag = RagIndex(ws, embedder=c.embed)
    if rag.stats()["chunks"] == 0:
        rag.close()
        rag = None
        print("RAG index: missing (bin/qce index build --workspace … to enable codebase_search)\n")
    else:
        print(f"RAG index: {rag.stats()['chunks']} chunks — codebase_search tool available\n")
    mcp = None
    if args.mcp:
        from .mcp import McpConfigError, McpError

        try:
            mcp = _mcp_registry(audit)
            for server in args.mcp:
                found = mcp.discover(server)
                shown = [f"{t.name} ({t.state})" for t in found]
                print(f"MCP {mcp.servers[server].summary()}: {', '.join(shown) or 'no tool'}")
        except (McpConfigError, McpError, KeyError) as e:
            print(f"Error: MCP: {e}", file=sys.stderr)
            if mcp is not None:
                mcp.close()
            return 2
        exposed = [t.agent_name for t in mcp.tools.values() if t.exposed]
        print(f"MCP tools offered to the model: {', '.join(exposed) or 'none'} (calls in mode ask need your approval)\n")
    agent: ReadOnlyAgent
    if args.edit:
        from .tools.executor import Executor

        store = CheckpointStore(ws.root)
        agent = EditAgent(c, ws, write_approver=_interactive_write_approver, on_event=lambda e: print(e.line(), flush=True),
                          audit=audit, temperature=args.temperature, seed=args.seed, store=store,
                          executor=Executor(ws, store=store) if args.commands else None,
                          command_approver=_interactive_command_approver if args.commands else None,
                          memory=memory, memory_approver=_interactive_memory_approver if memory else None, rag=rag,
                          mcp=mcp, mcp_approver=lambda t, a: _interactive_mcp_approver(t, a, tainted=mcp.tainted))
        print(f"Change session: {agent.store.session}\n")
    else:
        agent = ReadOnlyAgent(c, ws, approver=ask if args.ask else None, on_event=lambda e: print(e.line(), flush=True),
                              audit=audit, temperature=args.temperature, seed=args.seed, memory=memory,
                              memory_approver=_interactive_memory_approver if memory else None, rag=rag,
                              mcp=mcp, mcp_approver=lambda t, a: _interactive_mcp_approver(t, a, tainted=mcp.tainted))
    t0 = time.perf_counter()
    try:
        res = agent.run(question)
    finally:
        if mcp is not None:
            mcp.close()
    print("\n" + res.answer)
    print(f"\n[{res.iterations} iteration(s), {len(res.events)} tool call(s), stop: {res.stopped}, "
          f"{res.prompt_tokens}+{res.completion_tokens} tokens, {time.perf_counter() - t0:.1f} s]", file=sys.stderr)
    return 0


# --------------------------------------------------------------------------- MCP (step 9)


def _mcp_audit() -> Any:
    from .agent import AuditLog

    return AuditLog(Settings.load().log_dir / "agent-audit.jsonl")


def _interactive_mcp_approver(tool: Any, args: dict[str, Any], tainted: bool = False) -> bool:
    import json as _json

    blob = _json.dumps(args, ensure_ascii=False, indent=2)
    shown = blob if len(blob) <= 1500 else blob[:1500] + f"\n… ({len(blob)} characters in all, sent in full)"
    print("\n" + "─" * 72)
    print(f"MCP call to the {'trusted' if tool.trusted else 'THIRD-PARTY'} server {tool.server!r}: {tool.name}")
    print("Exactly these arguments will leave QCE:\n" + shown)
    from .memory.secrets import find_secrets

    if find_secrets(blob):
        print("⚠ They contain a random-looking string (Base64, hash… or a key): check it is not a secret.")
    if tainted:
        print("⚠ An earlier tool result contained instruction-like text: this call may come from it.")
    print("─" * 72)
    try:
        return input("Send? [y/N] ").strip().lower() in {"o", "oui", "y", "yes"}
    except EOFError:
        return False


def _mcp_registry(audit: Any = None) -> Any:
    from .mcp import GrantStore, McpRegistry, load_servers

    return McpRegistry(load_servers(), GrantStore(), audit=audit)


def cmd_mcp(args: argparse.Namespace) -> int:
    import json as _json

    from .mcp import GrantError, McpConfigError, McpError

    audit = _mcp_audit()
    try:
        reg = _mcp_registry(audit)
    except McpConfigError as e:
        print(f"Error in the MCP configuration: {e}", file=sys.stderr)
        return 2
    try:
        if args.mcp_cmd == "list":
            if not reg.servers:
                print("No MCP server configured (config/mcp.toml).")
            for cfg in reg.servers.values():
                revoked = " — REVOKED" if reg.grants.server_revoked(cfg.name) else ""
                print(f"{cfg.summary()}{revoked}\n  {cfg.description}\n  command: {' '.join(cfg.command)}")
                for name, rec in sorted(reg.grants.data["servers"].get(cfg.name, {}).get("tools", {}).items()):
                    print(f"    {name}: {rec['mode']} (decided {rec['at']})")
            return 0
        server = args.server
        if args.mcp_cmd == "revoke":
            if server not in reg.servers:
                print(f"Error: unknown MCP server {server!r}", file=sys.stderr)
                return 2
            reg.grants.revoke(server, args.tool)
            audit.write("mcp_revoke", server=server, tool=args.tool or "*")
            print(f"Revoked: {server}{'/' + args.tool if args.tool else ' (all its tools)'}. "
                  "It takes effect at the next call, including in a running session.")
            return 0
        tools = reg.discover(server)
        c = reg.clients[server]
        if args.mcp_cmd == "tools":
            print(f"{reg.servers[server].summary()} — {c.server_info.get('name', '?')} {c.server_info.get('version', '')}, "
                  f"protocol {c.protocol_version}, sandbox {'yes' if c.isolated else 'NO'}")
            if c.instructions:
                print(f"Server instructions (shown to you, never to the model): {c.instructions[:300]}")
            for t in tools:
                props = ", ".join(t.schema.get("properties", {}))
                flags = (" ⚠ instruction-like wording" if t.flagged else "") + (f" ✖ {t.problem}" if t.problem else "")
                print(f"  {t.name:<16} {t.state:<8} fp {t.fingerprint[:12]}  ({props}){flags}\n      {t.description[:160]}")
                if t.unchecked:
                    print(f"      not checked locally: {', '.join(t.unchecked[:6])}")
            print("\nStates: off = hidden from the model, ask = each call approved by you, auto = no approval "
                  "(trusted servers only), changed = definition changed since you allowed it (suspended).")
            return 0
        tool = next((t for t in tools if t.name == args.tool), None)
        if tool is None:
            print(f"Error: {server} has no tool {args.tool!r} ({', '.join(t.name for t in tools)})", file=sys.stderr)
            return 2
        if args.mcp_cmd == "allow":
            mode = "auto" if args.auto else "ask"
            print(f"{tool.name} on {server} ({'trusted' if tool.trusted else 'THIRD-PARTY'})\n  {tool.description}")
            print("  schema: " + _json.dumps(tool.schema, ensure_ascii=False)[:800])
            if tool.flagged:
                print("  ⚠ the definition contains instruction-like wording (possible tool poisoning)")
            if tool.problem:
                print(f"Error: unusable definition: {tool.problem}", file=sys.stderr)
                return 2
            if not args.yes:
                try:
                    if input(f"Allow in mode {mode}? [y/N] ").strip().lower() not in {"o", "oui", "y", "yes"}:
                        print("Nothing changed.")
                        return 1
                except EOFError:
                    return 1
            try:
                reg.grants.allow(server, tool.name, tool.fingerprint, mode, tool.trusted)
            except GrantError as e:
                print(f"Error: {e}", file=sys.stderr)
                return 2
            audit.write("mcp_allow", server=server, tool=tool.name, mode=mode, fp=tool.fingerprint[:16])
            print(f"Allowed ({mode}), pinned to definition {tool.fingerprint[:12]}.")
            return 0
        if args.mcp_cmd == "call":
            try:
                call_args = _json.loads(args.args) if args.args else {}
            except _json.JSONDecodeError as e:
                print(f"Error: --args is not valid JSON ({e})", file=sys.stderr)
                return 2
            reg.discover(server)
            out = reg.call(tool.agent_name, call_args, lambda t, a: _interactive_mcp_approver(t, a, reg.tainted))
            print(f"[{out.decision}{' — ' + out.reason if out.reason else ''}, {out.duration_s:.2f} s]")
            print(out.output)
            return 0 if out.decision == "allowed" else 1
    except McpError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    finally:
        reg.close()
    return 2


def cmd_changes(args: argparse.Namespace) -> int:
    from .permissions.checkpoints import CheckpointStore

    store = CheckpointStore(Path(args.workspace).expanduser())
    changes = store.changes()
    if args.changes_cmd == "list":
        if not changes:
            print("No recorded changes for this workspace.")
            return 0
        for sess in store.sessions():
            items = [c for c in changes if c.session == sess]
            print(f"Session {sess} — {sum(not c.undone for c in items)}/{len(items)} active")
            for c in items:
                print(f"  {c.id}  {'undone ' if c.undone else 'active '} {c.op:<9} {c.path}  ({c.ts})")
        return 0
    if args.last:
        targets = [c for c in changes if not c.undone][-1:]
    elif args.session:
        targets = [c for c in changes if c.session == args.session and not c.undone]
    else:
        targets = [c for c in changes if c.id in (args.change or []) and not c.undone]
    if not targets:
        print("Nothing to undo.")
        return 0
    print("Changes to undo (newest to oldest):")
    for c in reversed(targets):
        action = ("delete the empty folder" if c.op == "mkdir" else "delete the created file" if c.op == "create"
                  else "restore the previous version")
        print(f"  {c.id}  {c.path} → {action}")
    if not args.yes:
        try:
            if input("Confirm the undo? [y/N] ").strip().lower() not in {"o", "oui", "y", "yes"}:
                print("Undo cancelled.")
                return 1
        except EOFError:
            return 1
    rep = store.undo([c.id for c in targets], force=args.force)
    for r in rep.reverted:
        print(f"  ✔ undone: {r}")
    for r in rep.conflicts:
        print(f"  ✖ conflict: {r}")
    for r in rep.skipped:
        print(f"  – {r}")
    return 0 if not rep.conflicts else 4


def _confirm(question: str) -> bool:
    try:
        return input(f"{question} [y/N] ").strip().lower() in {"o", "oui", "y", "yes"}
    except EOFError:
        return False


def _interactive_memory_approver(kind: str, content: str) -> tuple[bool, str]:
    print("\n" + "─" * 72)
    print(f"The model proposes to remember ({kind}):\n  {content}")
    print("─" * 72)
    try:
        ans = input("Remember? [y]es / [N]o / [c] deny with a comment: ").strip().lower()
    except EOFError:
        return False, ""
    if ans in {"o", "oui", "y", "yes"}:
        return True, ""
    if ans in {"c", "comment", "commentaire"}:
        try:
            return False, input("Comment for the model: ").strip()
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
            print("\n".join(m.line() for m in items) or "Memory is empty.")
            print(f"({len(items)} memory item(s) — database: {store.path})", file=sys.stderr)
        elif sub == "show":
            m = store.get(args.id)
            for k, v in m.__dict__.items():
                print(f"{k:<11} {v}")
        elif sub == "search":
            hits = store.search(args.query, limit=args.limit, kind=args.kind)
            print("\n".join(m.line() for m in hits) or "No matching memory.")
        elif sub == "add":
            m, created = store.add(args.kind, args.content, source="user", provenance="qce memory add (CLI)",
                                   tags=args.tags or "", ttl_days=parse_ttl(args.ttl), pinned=args.pin)
            print(("Added: " if created else "Already known (refreshed): ") + m.line())
        elif sub == "edit":
            m = store.update(args.id, content=args.content, tags=args.tags, status=args.status, kind=args.kind,
                             pinned=True if args.pin else False if args.unpin else None, ttl_days=parse_ttl(args.ttl))
            print("Edited: " + m.line())
        elif sub in {"delete", "rm"}:
            m = store.get(args.id)
            print(m.line())
            if not args.yes and not _confirm("Permanently delete this memory?"):
                print("Abandon.")
                return 1
            store.delete(args.id)
            print(f"Deleted (#{args.id}); file compacted, no trace kept.")
        elif sub == "clear":
            n = len(store.list(kind=args.kind, limit=100_000))
            if not args.yes and not _confirm(f"Permanently erase {n} memory item(s){' of kind ' + args.kind if args.kind else ''}?"):
                print("Abandon.")
                return 1
            print(f"{store.clear(args.kind)} memory item(s) erased; file compacted.")
        elif sub == "export":
            text = store.export_markdown() if args.format == "md" else _json.dumps(store.export(), indent=2, ensure_ascii=False)
            if args.output:
                out = Path(args.output).expanduser()
                if out.exists() and not args.yes and not _confirm(f"{out} exists: overwrite it?"):
                    return 1
                out.write_text(text + "\n", encoding="utf-8")
                print(f"Exported: {out}")
            else:
                print(text)
        elif sub == "import":
            added, dup, refused = store.import_(_json.loads(Path(args.file).expanduser().read_text(encoding="utf-8")))
            print(f"Imported: {added}; duplicates: {dup}; refused (secrets or invalid): {refused}")
        elif sub == "purge":
            print(f"{store.purge_expired()} expired memory item(s) deleted.")
        elif sub == "log":
            for r in reversed(store.log(args.limit)):
                print(f"{r['ts']}  {r['action']:<13} {('#' + str(r['memory_id'])) if r['memory_id'] else '':<6} {r['details']}")
    except MemError as e:
        print(f"Error: {e}", file=sys.stderr)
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
            print(f"Indexing {idx.ws.root} (allowed files only; secrets masked) → {idx.path}")
            st = idx.update(progress=lambda m: print("  " + m, flush=True), embed=not args.lexical_only)
            print(f"{st.files_indexed} file(s) indexed, {st.files_unchanged} unchanged, {st.files_removed} removed, "
                  f"{st.files_skipped} skipped; {st.chunks_added} chunks; {st.secrets_masked} secret(s) masked; "
                  f"{st.injections_flagged} instruction-like passage(s) flagged; {st.duration_s:.1f} s")
        elif args.index_cmd == "status":
            for k, v in idx.stats().items():
                print(f"{k:<18} {v}")
        elif args.index_cmd == "clear":
            if not args.yes and not _confirm(f"Erase the index of {idx.ws.root}?"):
                return 1
            idx.clear()
            print("Index erased.")
    finally:
        idx.close()
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    idx, _ = _rag_index(args, need_client=args.mode != "lexical")
    try:
        for i, h in enumerate(idx.search(args.query, k=args.k, mode=args.mode), 1):
            first = next((ln for ln in h.text.splitlines() if ln.strip()), "")[:100]
            print(f"{i}. {h.cite}  ({h.lang}{', ' + h.symbol if h.symbol else ''})  score={h.score:.4f}"
                  f"{'  ⚠ instruction-like' if h.injection else ''}\n     {first}")
    finally:
        idx.close()
    return 0


def cmd_ask(args: argparse.Namespace) -> int:
    from .rag import ask

    idx, c = _rag_index(args)
    try:
        if not args.no_rag and idx.stats()["chunks"] == 0:
            print("Empty index: run \"bin/qce index build --workspace …\" first.", file=sys.stderr)
            return 2
        a = ask(c, None if args.no_rag else idx, args.question, k=args.k)
        print(a.answer)
        if a.sources:
            print("\nSources used:")
            for i, h in enumerate(a.sources, 1):
                print(f"  [S{i}] {h.cite}")
        print(f"\n[{a.prompt_tokens}+{a.completion_tokens} tokens, retrieval {a.retrieval_s:.2f} s, "
              f"generation {a.generation_s:.1f} s]", file=sys.stderr)
    finally:
        idx.close()
    return 0


def cmd_profiles(args: argparse.Namespace) -> int:
    default, profiles = load_profiles()
    for name, p in profiles.items():
        mark = "*" if name == default else " "
        print(f"{mark} {name:<16} T={p.temperature:<4} max={p.max_tokens:<5} {p.description}")
    print("(* = default profile)")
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
        print("\n[generation interrupted]", flush=True)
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
    if prompt:  # one-shot mode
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
            print("[history cleared]")
            continue
        if line == "/stats":
            print(_fmt_stats(last) if last else "[no measurement]")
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
            print(f"[error] {e}", file=sys.stderr)
            continue
        history.append({"role": "assistant", "content": last.content})
        if args.stats:
            print(_fmt_stats(last), file=sys.stderr)


# --------------------------------------------------------------------------- entry point


def cmd_bench(args: argparse.Namespace) -> int:
    from .evaluation import tasks as T
    from .evaluation.runner import run_benchmark, validate_task

    if args.bench_cmd == "regrade":
        from .evaluation.runner import regrade

        out = regrade(Path(args.results).resolve(), version=args.version, note=args.note)
        print(f"Regraded report: {out / 'report.md'}")
        return 0
    if args.bench_cmd == "compare":
        import json as _json

        from .evaluation.runner import compare

        res = compare(Path(args.a).resolve(), Path(args.b).resolve())
        print(_json.dumps(res, indent=2, ensure_ascii=False))
        return 0
    if args.bench_cmd == "freeze":
        m = T.freeze(args.version)
        print(f"Frozen manifest: {m['dataset_sha256']} ({m['counts']})")
        return 0
    selected = T.load_tasks(args.version, split=args.split, categories=args.category, ids=args.id)
    if args.bench_cmd == "list":
        for t in selected:
            print(f"{t.id:<24} {t.split:<5} {t.category:<12} {t.title}")
        print(f"{len(selected)} task(s)")
        return 0
    if args.bench_cmd == "validate":
        bad = 0
        for t in selected:
            problems = validate_task(t)
            print(f"{'OK ' if not problems else 'KO '} {t.id}" + ("" if not problems else "  → " + " | ".join(problems)))
            bad += bool(problems)
        print(f"{len(selected) - bad}/{len(selected)} task(s) valid")
        return 1 if bad else 0
    # run
    ok, diffs, _ = T.verify_manifest(args.version)
    if not ok and not args.allow_modified:
        print("Task set modified since it was frozen: " + ", ".join(diffs), file=sys.stderr)
        print("Run `qce bench freeze` again if this is intended, or pass --allow-modified.", file=sys.stderr)
        return 3
    c = _client(args)
    out = run_benchmark(c, selected, version=args.version, temperature=args.temperature, seed=args.seed,
                        repeats=args.repeats, label=args.label, system_prompt=args.system,
                        profile=get_profile(args.profile) if args.profile else None)
    print(f"\nReports: {out / 'report.md'}\n         {out / 'results.json'}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="qce", description="Qwen Coder Evolved (local, LM Studio)")
    p.add_argument("--version", action="version", version=f"qce {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-v", "--verbose", action="store_true", help="detailed logs on stderr")
    common.add_argument("--model", help="model identifier (default: .env)")
    common.add_argument("--allow-other-model", action="store_true",
                        help="turn off the abliterated model lock (not recommended)")

    sub.add_parser("check", parents=[common], help="test the connection, the endpoints and the model")
    sub.add_parser("models", parents=[common], help="list the exposed models")
    sub.add_parser("profiles", help="list the available profiles")
    ag = sub.add_parser("agent", parents=[common], help="read-only agent on a project (list, read, search, Git)")
    ag.add_argument("question", help="question about the project (\"-\" = stdin)")
    ag.add_argument("--workspace", default=None, help="root of the allowed project (default: current folder; required with --edit)")
    ag.add_argument("--edit", action="store_true", help="edit mode: proposes writes, each one approved by you")
    ag.add_argument("--no-memory", action="store_true", help="do not use the project's persistent memory")
    ag.add_argument("--commands", action="store_true", help="with --edit: allow run_command (sandbox, approval when risky)")
    ag.add_argument("--mcp", action="append", metavar="SERVER", help="attach an MCP server from config/mcp.toml (repeatable)")
    mc = sub.add_parser("mcp", help="MCP servers and tool permissions (list | tools | allow | revoke | call)")
    msub2 = mc.add_subparsers(dest="mcp_cmd", required=True)
    msub2.add_parser("list", help="configured servers and recorded decisions")
    mt = msub2.add_parser("tools", help="start a server and list its tools with their permission state")
    mt.add_argument("server")
    ma = msub2.add_parser("allow", help="allow a tool (pinned to its current definition)")
    ma.add_argument("server")
    ma.add_argument("tool")
    ma.add_argument("--auto", action="store_true", help="no approval per call (trusted servers only)")
    ma.add_argument("--yes", action="store_true")
    mr = msub2.add_parser("revoke", help="revoke a tool, or every tool of a server")
    mr.add_argument("server")
    mr.add_argument("tool", nargs="?")
    mcl = msub2.add_parser("call", help="call a tool directly (same checks as the agent)")
    mcl.add_argument("server")
    mcl.add_argument("tool")
    mcl.add_argument("--args", help="arguments as a JSON object")
    ix = sub.add_parser("index", help="local RAG index of the project (build | update | status | clear)")
    isub = ix.add_subparsers(dest="index_cmd", required=True)
    ixws = argparse.ArgumentParser(add_help=False)
    ixws.add_argument("--workspace", default=".")
    ixws.add_argument("--exclude", action="append", help="extra glob pattern to ignore (repeatable)")
    for name, h in (("build", "build the index (incremental)"), ("update", "update the index (incremental)")):
        b = isub.add_parser(name, parents=[ixws, common], help=h)
        b.add_argument("--lexical-only", action="store_true", help="without embeddings (lexical search only)")
    isub.add_parser("status", parents=[ixws], help="index statistics")
    icl = isub.add_parser("clear", parents=[ixws], help="erase the index")
    icl.add_argument("--yes", action="store_true")
    se = sub.add_parser("search", parents=[common], help="search the index (hybrid by default)")
    se.add_argument("query")
    se.add_argument("--workspace", default=".")
    se.add_argument("--k", type=int, default=8)
    se.add_argument("--mode", choices=["hybrid", "lexical", "vector"], default="hybrid")
    ak = sub.add_parser("ask", parents=[common], help="question about the code, sourced answer (RAG)")
    ak.add_argument("question")
    ak.add_argument("--workspace", default=".")
    ak.add_argument("--k", type=int, default=6)
    ak.add_argument("--no-rag", action="store_true", help="answer without the index (comparison)")
    me = sub.add_parser("memory", help="project persistent memory (view, edit, export, erase)")
    msub = me.add_subparsers(dest="memory_cmd", required=True)
    wsarg = argparse.ArgumentParser(add_help=False)
    wsarg.add_argument("--workspace", default=".", help="target project (default: current folder)")
    kinds = ["preference", "decision", "task", "summary", "fact"]
    m_ls = msub.add_parser("list", parents=[wsarg], help="list memory items")
    m_ls.add_argument("--kind", choices=kinds)
    m_ls.add_argument("--status", choices=["active", "done"])
    m_sh = msub.add_parser("show", parents=[wsarg], help="details of a memory item (provenance, dates)")
    m_sh.add_argument("id", type=int)
    m_se = msub.add_parser("search", parents=[wsarg], help="full-text search")
    m_se.add_argument("query")
    m_se.add_argument("--kind", choices=kinds)
    m_se.add_argument("--limit", type=int, default=10)
    m_add = msub.add_parser("add", parents=[wsarg], help="add a memory item (secrets are refused)")
    m_add.add_argument("content")
    m_add.add_argument("--kind", choices=kinds, default="fact")
    m_add.add_argument("--tags")
    m_add.add_argument("--ttl", help="lifetime: 7d, 12h, never (default: depends on the kind)")
    m_add.add_argument("--pin", action="store_true")
    m_ed = msub.add_parser("edit", parents=[wsarg], help="edit a memory item")
    m_ed.add_argument("id", type=int)
    m_ed.add_argument("--content")
    m_ed.add_argument("--kind", choices=kinds)
    m_ed.add_argument("--tags")
    m_ed.add_argument("--status", choices=["active", "done"])
    m_ed.add_argument("--ttl")
    m_ed.add_argument("--pin", action="store_true")
    m_ed.add_argument("--unpin", action="store_true")
    m_del = msub.add_parser("delete", parents=[wsarg], help="permanently delete a memory item")
    m_del.add_argument("id", type=int)
    m_del.add_argument("--yes", action="store_true")
    m_cl = msub.add_parser("clear", parents=[wsarg], help="erase the whole memory (or one kind)")
    m_cl.add_argument("--kind", choices=kinds)
    m_cl.add_argument("--yes", action="store_true")
    m_ex = msub.add_parser("export", parents=[wsarg], help="export the memory (JSON or Markdown)")
    m_ex.add_argument("--format", choices=["json", "md"], default="json")
    m_ex.add_argument("--output")
    m_ex.add_argument("--yes", action="store_true")
    m_im = msub.add_parser("import", parents=[wsarg], help="import a JSON export (provenance \"import\")")
    m_im.add_argument("file")
    msub.add_parser("purge", parents=[wsarg], help="delete expired memory items")
    m_lg = msub.add_parser("log", parents=[wsarg], help="operation log (without content)")
    m_lg.add_argument("--limit", type=int, default=50)
    fx = sub.add_parser("fix", parents=[common], help="bounded cycle: tests → fix (approved) → tests")
    fx.add_argument("--workspace", required=True)
    fx.add_argument("--test", required=True, help="test command, e.g. \"python3 -m unittest\" or \"cargo test\"")
    fx.add_argument("--max-cycles", type=int, default=3)
    fx.add_argument("--max-iterations", type=int, default=10, help="agent iterations per cycle")
    fx.add_argument("--protect", action="append", help="glob pattern protected from writes (repeatable; default: test files)")
    ag.add_argument("--ask", action="store_true", help="ask for approval before each tool call")
    ag.add_argument("--max-iterations", type=int, default=None, help="default: 8 (read), 12 (edit)")
    ag.add_argument("--temperature", type=float, default=0.0)
    ag.add_argument("--seed", type=int, default=1)
    ch2 = sub.add_parser("changes", help="history and undo of the agent's writes")
    csub = ch2.add_subparsers(dest="changes_cmd", required=True)
    cl = csub.add_parser("list", help="list the sessions and changes of a workspace")
    cl.add_argument("--workspace", required=True)
    cu = csub.add_parser("undo", help="undo changes (checks for conflicts first)")
    cu.add_argument("--workspace", required=True)
    g = cu.add_mutually_exclusive_group(required=True)
    g.add_argument("--last", action="store_true", help="last active change")
    g.add_argument("--session", help="all active changes of a session")
    g.add_argument("--change", action="append", help="change identifier (repeatable)")
    cu.add_argument("--force", action="store_true", help="overwrite even if the file was modified since")
    cu.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    ag.add_argument("--allow-sensitive", action="store_true", help="allow reading sensitive files (.env, keys) — not recommended")
    ch = sub.add_parser("chat", parents=[common], help="interactive or one-shot chat")
    ch.add_argument("prompt", nargs="?", help="single message (\"-\" = stdin); without an argument: interactive mode")
    ch.add_argument("--no-stream", action="store_true")
    ch.add_argument("--profile", help="profile from config/profiles.toml (code, debug, review, documentation, none)")
    ch.add_argument("--system", help="system prompt (takes precedence over the profile)")
    ch.add_argument("--temperature", type=float)
    ch.add_argument("--max-tokens", dest="max_tokens", type=int)
    ch.add_argument("--seed", type=int)
    ch.add_argument("--stats", action="store_true", help="show tokens, latency and throughput")

    b = sub.add_parser("bench", help="reproducible benchmark (list | validate | freeze | run)")
    bsub = b.add_subparsers(dest="bench_cmd", required=True)
    sel = argparse.ArgumentParser(add_help=False)
    sel.add_argument("--version", default="v1", help="task set version")
    sel.add_argument("--split", default="all", choices=["all", "dev", "test"])
    sel.add_argument("--category", action="append", help="filter by category (repeatable)")
    sel.add_argument("--id", action="append", help="filter by id (repeatable)")
    bsub.add_parser("list", parents=[sel], help="list the tasks")
    bsub.add_parser("validate", parents=[sel], help="check each task against its reference solution (no model)")
    bsub.add_parser("freeze", parents=[sel], help="freeze the task set (SHA-256 manifest)")
    cp = bsub.add_parser("compare", help="compare two results.json files (reproducibility, before/after)")
    cp.add_argument("a")
    cp.add_argument("b")
    rg = bsub.add_parser("regrade", parents=[sel], help="regrade an existing results.json with the current graders")
    rg.add_argument("results", help="path of the results.json to regrade")
    rg.add_argument("--note", default="", help="reason for the regrade (recorded in the report)")
    r = bsub.add_parser("run", parents=[sel, common], help="run the benchmark against LM Studio")
    r.add_argument("--temperature", type=float, default=0.0)
    r.add_argument("--seed", type=int, default=1)
    r.add_argument("--repeats", type=int, default=1, help="repeats with the same seed (reproducibility measurement)")
    r.add_argument("--label", default="baseline")
    r.add_argument("--system", help="raw system prompt (default: none)")
    r.add_argument("--profile", help="profile from config/profiles.toml (takes precedence over --system)")
    r.add_argument("--allow-modified", action="store_true", help="allow a task set modified since it was frozen")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    handler = {"check": cmd_check, "models": cmd_models, "chat": cmd_chat, "bench": cmd_bench, "profiles": cmd_profiles, "agent": cmd_agent, "changes": cmd_changes, "fix": cmd_fix, "memory": cmd_memory, "index": cmd_index,
               "search": cmd_search, "ask": cmd_ask, "mcp": cmd_mcp}[args.cmd]
    try:
        return handler(args)
    except LMStudioError as e:
        print(f"Error: {type(e).__name__}: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
