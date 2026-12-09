"""Protocol v1 between the desktop process and the QCE engine.

Lecture seule par défaut. Mode édition (`op: "agent", mode: "edit"`) : l'agent des étapes 5-6 propose des écritures
(diff) et, si `commands` est vrai, des commandes ; CHAQUE écriture et chaque commande « à valider » est envoyée au
bureau sous forme de trame `approval`, et n'est appliquée qu'après une trame `decision` explicite lue sur stdin.
Aucune décision (canal fermé, trame invalide, mauvais identifiant) vaut refus. Les commandes « refusées » par la
politique ne sont jamais présentées. Toutes les protections du moteur restent actives (confinement, sensibles,
.git, bac à sable, sauvegardes annulables).
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener, install_opener

HERE = Path(__file__).resolve().parent
ENGINE = HERE if (HERE / "src" / "qce").is_dir() else HERE.parents[2]
sys.path.insert(0, str(ENGINE / "src"))

from qce.agent.edit_agent import CLAIM_RE, EditAgent
from qce.agent.readonly_agent import ReadOnlyAgent, ToolEvent
from qce.permissions.checkpoints import CheckpointStore
from qce.tools.executor import Executor
from qce.config import ModelLock, Settings
from qce.lmstudio.client import ChatResult, LMStudioClient, StreamDelta
from qce.lmstudio.errors import (
    APIError, ContextOverflowError, ModelMismatchError, NetworkPolicyError,
    RequestTimeoutError, ServerUnavailableError,
)
from qce.permissions.policy import SKIP_DIRS, AccessDenied, Workspace
from qce.profiles import get_profile
from qce.tools.readonly import ToolError, make_tools

MAX_REQUEST = 320_000
TOOL_LABELS = {
    "list_directory": "Browsing files",
    "read_file": "Reading a file",
    "search_text": "Searching files",
    "git_inspect": "Checking Git",
    "create_directory": "Creating a folder",
    "create_file": "Creating a file",
    "edit_file": "Editing a file",
    "insert_lines": "Inserting into a file",
    "replace_lines": "Replacing lines",
    "run_command": "Running a command",
}
SKIPPED = frozenset(name.casefold() for name in SKIP_DIRS)
DECISIONS = {
    "autorisé": "Operation performed",
    "refusé": "Denied (engine protection or your decision)",
    "invalide": "Invalid call or arguments",
    "erreur": "The tool failed",
    "répété": "Call already handled",
}


class DesktopWorkspace(Workspace):
    def check_not_sensitive(self, real: Path) -> None:
        super().check_not_sensitive(real)
        if any(part.casefold() in SKIPPED for part in real.relative_to(self.root).parts):
            raise AccessDenied("This internal folder is excluded from reads.")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def emit(kind: str, **data) -> None:
    print(json.dumps({"v": 1, "kind": kind, **data}, allow_nan=False), flush=True)


def client() -> LMStudioClient:
    settings = Settings.load()
    url = urlsplit(settings.base_url)
    hosts = {"127.0.0.1": "127.0.0.1", "localhost": "127.0.0.1", "::1": "[::1]"}
    if (
        url.scheme != "http" or url.hostname not in hosts or url.username is not None
        or url.path not in ("", "/") or url.query or url.fragment
    ):
        raise NetworkPolicyError("Use a local loopback HTTP address for LM Studio.")
    base_url = f"http://{hosts[url.hostname]}:{url.port or 80}"
    # No system proxies or redirects, including when the core retries or falls back to REST v0.
    install_opener(build_opener(ProxyHandler({}), NoRedirect()))
    lock = ModelLock.load()
    settings = replace(settings, base_url=base_url, allow_network=False, max_retries=0)
    if settings.model != lock.api_model_id:
        raise ModelMismatchError("The configured model does not match the locked QCE model.")
    return LMStudioClient(settings, lock=lock)


def workspace(request: dict) -> Workspace:
    root = Path(request["root"])
    meta = root.stat()
    if (meta.st_dev, meta.st_ino) != (request["device"], request["inode"]) or root.resolve() != root:
        raise AccessDenied("The folder has changed. Open it again from the picker.")
    return DesktopWorkspace(root)


def path_in(ws: Workspace, raw: str) -> Path:
    path = Path(raw)
    if path.is_absolute() or len(raw) > 4096 or any(ord(c) < 32 or ord(c) == 127 for c in raw):
        raise AccessDenied("Invalid relative path.")
    current = ws.root
    for part in path.parts:
        if part == ".." or part.casefold() in SKIPPED:
            raise AccessDenied("Path not allowed in the explorer.")
        current = current / part
        if current.is_symlink():
            raise AccessDenied("Symbolic links are ignored by the explorer.")
        ws.check_not_sensitive(current)
    return ws.resolve(current)


def git_metadata_is_local(ws: Workspace) -> bool:
    git = ws.root / ".git"
    return git.is_dir() and not git.is_symlink()


def list_folder(ws: Workspace, raw: str) -> dict:
    folder = path_in(ws, raw)
    entries = []
    truncated = False
    with os.scandir(folder) as children:
        for child in children:
            if child.name.casefold() in SKIPPED or child.is_symlink() or ws.is_sensitive(Path(child.path)):
                continue
            if any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in child.name):
                continue
            is_folder = child.is_dir(follow_symlinks=False)
            if not is_folder and not child.is_file(follow_symlinks=False):
                continue
            if len(entries) == ws.limits.max_list_entries:
                truncated = True
                break
            entries.append({"name": child.name, "path": ws.rel(Path(child.path)), "folder": is_folder})
    entries.sort(key=lambda row: (not row["folder"], row["name"].casefold(), row["name"]))
    return {"entries": entries, "truncated": truncated}


def reports() -> list[dict]:
    runs = []
    for report in sorted((ENGINE / "reports" / "benchmarks").glob("*/results.json"), reverse=True):
        try:
            data = json.loads(report.read_text(encoding="utf-8"))
            meta, summary = data["meta"], data["summary"]["overall"]
            total, passed = summary["tasks_total"], summary["tasks_passed"]
            if not (type(total) is int and type(passed) is int and 0 <= passed <= total):
                continue
            latency = summary.get("latency_mean_s")
            runs.append({
                "source": report.relative_to(ENGINE).as_posix(), "label": meta["label"],
                "profile": (meta.get("params") or {}).get("profile"), "total": total,
                "passed": passed, "errors": summary.get("errors", 0),
                "truncated": summary.get("truncated", 0),
                "latency": latency if isinstance(latency, (int, float)) and math.isfinite(latency) else None,
            })
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return runs


MAX_DECISION = 4096


def read_decision(approval_id: int) -> tuple[bool, str]:
    """Attend la décision humaine pour `approval_id`. Toute anomalie vaut refus (jamais d'accord implicite)."""
    line = sys.stdin.buffer.readline(MAX_DECISION + 1)
    if not line or len(line) > MAX_DECISION:
        return False, ""
    try:
        frame = json.loads(line)
    except ValueError:
        return False, ""
    if not (isinstance(frame, dict) and frame.get("v") == 1 and frame.get("kind") == "decision"
            and frame.get("id") == approval_id):
        return False, ""
    comment = frame.get("comment") if isinstance(frame.get("comment"), str) else ""
    return frame.get("approve") is True, comment[:500]


class Approvals:
    """Demandes de validation envoyées au bureau, numérotées dans l'ordre."""

    def __init__(self) -> None:
        self.count = 0

    def write(self, proposal) -> tuple[bool, str]:
        self.count += 1
        emit("approval", request={
            "id": self.count, "kind": "write", "summary": proposal.summary, "path": proposal.rel,
            "op": proposal.op, "diff": proposal.diff[:60_000], "notes": list(proposal.notes),
        })
        return read_decision(self.count)

    def command(self, argv: list[str], decision) -> tuple[bool, str]:
        self.count += 1
        emit("approval", request={
            "id": self.count, "kind": "command", "summary": " ".join(argv)[:500], "reason": decision.reason,
            "category": decision.category, "network": bool(decision.network), "destructive": bool(decision.destructive),
        })
        return read_decision(self.count)


SHELL_BLOCK = re.compile(r"```(?:bash|sh|shell|zsh|console|plaintext|text)?\n(.*?)```", re.DOTALL | re.IGNORECASE)
ACTION_INTENT = re.compile(r"\b(?:cr[ée]e[rz]?|supprime[rz]?|efface[rz]?|modifie[rz]?|ex[ée]cute[rz]?|lance[rz]?|"
                           r"renomme[rz]?|d[ée]place[rz]?|[ée]cris|installe[rz]?|touch|mkdir|rm|create|delete|run|remove|edit|"
                           r"modify|write|rename|move|install|execute)\b", re.IGNORECASE)


def proposed_commands(text: str) -> list[str]:
    """Commandes écrites dans le texte de la réponse (blocs shell) : de simples propositions."""
    found: list[str] = []
    for block in SHELL_BLOCK.findall(text):
        for line in block.splitlines():
            line = line.strip().removeprefix("$ ").strip()
            if line and not line.startswith("#") and re.match(r"[a-z~./][\w./~-]*(\s|$)", line):
                found.append(line[:300])
    return found[:10]


def execution_report(executed: list[dict], writes: list[dict], proposed: list[str], why_not: str,
                     claims: bool = False) -> str:
    """Bilan déterministe ajouté à la réponse : ce qui a été réellement fait vs simplement proposé."""
    lines = ["", "---", "**Actions actually performed:**"]
    if not executed and not writes:
        lines.append("- none (nothing was written or run)")
        if claims:
            lines.append("- ⚠ **The answer above claims an action that did NOT happen.** Check the disk.")
    lines += [f"- file {w['op']}: `{w['path']}`" for w in writes]
    lines += [f"- command run in the sandbox: `{e['command']}` → exit code {e['returncode']}"
              + (f", files changed: {', '.join(e['changed'])}" if e["changed"] else "") for e in executed]
    if proposed:
        lines += ["", "**Proposed in the text, NOT run:**"] + [f"- `{c}`" for c in proposed]
        lines.append(f"_{why_not}_")
    return "\n".join(lines)


def display_root(root: Path) -> str:
    home = Path.home()
    return "~/" + root.relative_to(home).as_posix() if home in root.parents else str(root)


def tool_event(event: ToolEvent, run_id: str, index: int) -> None:
    emit("tool", event={
        "id": f"{run_id}-{index}", "tool": event.tool if event.tool in TOOL_LABELS else "unknown_tool",
        "decision": event.decision, "subject": TOOL_LABELS.get(event.tool, "Unrecognized tool"),
        "detail": DECISIONS.get(event.decision, "Engine decision"),
        "durationMs": round(event.duration_s * 1000),
    })


def dispatch(request: dict):
    operation = request["op"]
    if operation == "reports":
        return reports()
    if operation in {"list", "read", "search", "git", "agent", "changes", "undo"}:
        ws = workspace(request)
        if operation == "changes":
            store = CheckpointStore(ws.root)
            return [{"id": c.id, "session": c.session, "op": c.op, "path": c.path, "ts": c.ts, "undone": c.undone}
                    for c in store.changes()][-200:]
        if operation == "undo":
            session = request["session"]
            if not isinstance(session, str) or not re.fullmatch(r"[\w-]{1,64}", session):
                raise ValueError("Invalid session.")
            report = CheckpointStore(ws.root).undo_session(session)
            return {"reverted": report.reverted, "conflicts": report.conflicts, "skipped": report.skipped}
        if operation == "list":
            return list_folder(ws, request["path"])
        if operation in {"read", "search", "git"}:
            tools = make_tools(ws)
            if operation == "read":
                path = path_in(ws, request["path"])
                if not path.is_file():
                    raise ToolError("No text file at this location.")
                line = request["line"]
                output = tools["read_file"].func(path=ws.rel(path), start_line=line)
                match = re.search(r"start_line=(\d+)\)$", output.split("\n", 1)[0])
                return {"text": output, "nextLine": int(match[1]) if match else None}
            if operation == "search":
                query = request["query"].strip()
                if not query or len(query) > 200:
                    raise ToolError("Enter between 1 and 200 characters to search for.")
                return tools["search_text"].func(query=query)
            if not git_metadata_is_local(ws):
                raise ToolError("Git is available only for a repository whose .git folder is local to the project.")
            return tools["git_inspect"].func(action="status")

    lm = client()
    model = lm.verify_model()
    if operation == "status":
        profile = "custom" if lm.settings.system_prompt else get_profile().name
        return {"model": model.key, "profile": profile, "loaded": model.loaded,
                "context": model.loaded_context_length}
    if operation == "agent":
        count = 0

        def on_event(event: ToolEvent) -> None:
            nonlocal count
            count += 1
            tool_event(event, request["run_id"], count)

        question = request["question"]
        if not question.strip() or len(question) > 12000:
            raise ValueError("Question too long or empty.")
        def approve(tool: str, _args: dict) -> bool:
            return tool != "git_inspect" or git_metadata_is_local(ws)

        mode = request.get("mode", "read")
        if mode not in ("read", "edit"):
            raise ValueError("Unknown agent mode.")
        if mode == "read":
            result = ReadOnlyAgent(lm, ws, approver=approve, on_event=on_event).run(question)
            return {"answer": result.answer, "stop": result.stopped, "mode": "read"}
        commands = request.get("commands") is True
        store = CheckpointStore(ws.root)
        approvals = Approvals()
        agent = EditAgent(lm, ws, write_approver=approvals.write, store=store, on_event=on_event,
                          executor=Executor(ws, store=store) if commands else None,
                          command_approver=approvals.command if commands else None)
        where = display_root(ws.root)
        context = (f"[Context: the open working folder is {where} (root \".\"). A file \"example.txt\" is "
                   f"created directly in {where}. No other folder is accessible.]\n")
        result = agent.run(context + question)
        changes = [{"id": c.id, "op": c.op, "path": c.path} for c in store.changes()
                   if c.session == store.session and not c.undone]
        executed = [{"command": " ".join(r.argv)[:300], "returncode": r.returncode, "timed_out": r.timed_out,
                     "changed": r.changed[:10]} for r in agent.command_results]
        ran = {e["command"] for e in executed}
        proposed = [c for c in proposed_commands(result.answer) if c not in ran]
        why = ("Turn on \"Commands\" so QCE can run them (with your approval when needed)."
               if not commands else "The model only wrote them; they were not run.")
        answer = result.answer + execution_report(executed, [{"op": c["op"], "path": c["path"]} for c in changes], proposed,
                                                  why, claims=bool(CLAIM_RE.search(result.answer)))
        return {"answer": answer, "stop": result.stopped, "mode": "edit", "session": store.session, "changes": changes,
                "execution": {"workspace": where, "writes": changes, "executed": executed, "proposed_only": proposed}}
    if operation == "chat":
        messages = request["messages"]
        if not 1 <= len(messages) <= 24 or messages[-1]["role"] != "user":
            raise ValueError("Invalid chat history.")
        if any(m["role"] not in ("user", "assistant") or len(m["content"]) > 16000 for m in messages):
            raise ValueError("Invalid chat message.")
        profile = get_profile()
        prompt = lm.settings.system_prompt or profile.system_prompt
        params = {} if lm.settings.system_prompt else {
            key: getattr(profile, key) for key in ("temperature", "top_p", "min_p", "max_tokens")
        }
        if prompt:
            messages = [{"role": "system", "content": prompt}, *messages]
        # The engine checks the model on the SSE stream; only its final result is committed.
        for part in lm.chat_stream(messages, **params):
            if isinstance(part, StreamDelta):
                emit("delta", text=part.text)
            elif isinstance(part, ChatResult):
                if part.model != model.key:
                    raise ModelMismatchError("The stream does not identify the expected QCE model.")
                if not part.content.strip():
                    raise ToolError("The model returned an empty answer.")
                answer = part.content
                proposed = proposed_commands(answer)
                if proposed or ACTION_INTENT.search(messages[-1]["content"]):
                    answer += ("\n\n---\n**Simple chat: no action was performed.** Nothing was written or run"
                               + ("; the commands above are only proposals" if proposed else "") + ". For "
                               "QCE to act, open the relevant folder (e.g. Downloads) with the picker and choose "
                               "\"Approved edits\" (and \"Commands\" if needed): every action will be submitted to you.")
                return {"answer": answer, "stop": part.finish_reason,
                        "execution": {"executed": [], "writes": [], "proposed_only": proposed}}
        raise ToolError("The LM Studio stream was interrupted.")
    raise ValueError("Unknown operation.")


def main() -> None:
    try:
        # Une requête par ligne : en mode édition, stdin reste ouvert pour les trames « decision ».
        raw = sys.stdin.buffer.readline(MAX_REQUEST + 1)
        if len(raw) > MAX_REQUEST:
            raise ValueError("Request too large.")
        request = json.loads(raw)
        if request.get("v") != 1:
            raise ValueError("Incompatible protocol.")
        emit("result", data=dispatch(request))
    except ServerUnavailableError:
        emit("error", message="LM Studio is unreachable. Start its local server, then try again.")
    except RequestTimeoutError:
        emit("error", message="LM Studio timed out.")
    except ModelMismatchError:
        emit("error", message="The locked QCE model is unavailable. Check the model loaded in LM Studio.")
    except ContextOverflowError:
        emit("error", message="The message exceeds the model’s context. Try shortening it.")
    except NetworkPolicyError:
        emit("error", message="Set a local HTTP address for LM Studio.")
    except APIError:
        emit("error", message="LM Studio rejected the request. Check the model and the local server.")
    except (ToolError, AccessDenied) as exc:
        emit("error", message=str(exc)[:400])
    except (OSError, ValueError, KeyError, TypeError):
        emit("error", message="The local request or the folder is no longer accessible.")


if __name__ == "__main__":
    main()
