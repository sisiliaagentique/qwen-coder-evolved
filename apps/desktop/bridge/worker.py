"""Protocol v1 between the desktop process and the QCE read-only APIs."""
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

from qce.agent.readonly_agent import ReadOnlyAgent, ToolEvent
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
    "list_directory": "Exploration des fichiers",
    "read_file": "Lecture d’un fichier",
    "search_text": "Recherche dans les fichiers",
    "git_inspect": "Consultation de Git",
}
SKIPPED = frozenset(name.casefold() for name in SKIP_DIRS)
DECISIONS = {
    "autorisé": "Opération exécutée",
    "refusé": "Bloqué par la politique de lecture seule",
    "invalide": "Appel ou arguments invalides",
    "erreur": "L’outil a échoué",
    "répété": "Appel déjà traité",
}


class DesktopWorkspace(Workspace):
    def check_not_sensitive(self, real: Path) -> None:
        super().check_not_sensitive(real)
        if any(part.casefold() in SKIPPED for part in real.relative_to(self.root).parts):
            raise AccessDenied("Ce dossier interne est exclu des lectures.")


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
        raise NetworkPolicyError("Utilise une adresse HTTP de boucle locale pour LM Studio.")
    base_url = f"http://{hosts[url.hostname]}:{url.port or 80}"
    # No system proxies or redirects, including when the core retries or falls back to REST v0.
    install_opener(build_opener(ProxyHandler({}), NoRedirect()))
    lock = ModelLock.load()
    settings = replace(settings, base_url=base_url, allow_network=False, max_retries=0)
    if settings.model != lock.api_model_id:
        raise ModelMismatchError("Le modèle configuré ne correspond pas au modèle QCE verrouillé.")
    return LMStudioClient(settings, lock=lock)


def workspace(request: dict) -> Workspace:
    root = Path(request["root"])
    meta = root.stat()
    if (meta.st_dev, meta.st_ino) != (request["device"], request["inode"]) or root.resolve() != root:
        raise AccessDenied("Le dossier a changé. Ouvre-le de nouveau depuis le sélecteur.")
    return DesktopWorkspace(root)


def path_in(ws: Workspace, raw: str) -> Path:
    path = Path(raw)
    if path.is_absolute() or len(raw) > 4096 or any(ord(c) < 32 or ord(c) == 127 for c in raw):
        raise AccessDenied("Chemin relatif invalide.")
    current = ws.root
    for part in path.parts:
        if part == ".." or part.casefold() in SKIPPED:
            raise AccessDenied("Chemin interdit dans l’explorateur.")
        current = current / part
        if current.is_symlink():
            raise AccessDenied("Les liens symboliques sont ignorés par l’explorateur.")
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


def tool_event(event: ToolEvent, run_id: str, index: int) -> None:
    emit("tool", event={
        "id": f"{run_id}-{index}", "tool": event.tool if event.tool in TOOL_LABELS else "outil_inconnu",
        "decision": event.decision, "subject": TOOL_LABELS.get(event.tool, "Outil non reconnu"),
        "detail": DECISIONS.get(event.decision, "Décision du moteur"),
        "durationMs": round(event.duration_s * 1000),
    })


def dispatch(request: dict):
    operation = request["op"]
    if operation == "reports":
        return reports()
    if operation in {"list", "read", "search", "git", "agent"}:
        ws = workspace(request)
        if operation == "list":
            return list_folder(ws, request["path"])
        if operation in {"read", "search", "git"}:
            tools = make_tools(ws)
            if operation == "read":
                path = path_in(ws, request["path"])
                if not path.is_file():
                    raise ToolError("Aucun fichier texte à cet emplacement.")
                line = request["line"]
                output = tools["read_file"].func(path=ws.rel(path), start_line=line)
                match = re.search(r"start_line=(\d+)\)$", output.split("\n", 1)[0])
                return {"text": output, "nextLine": int(match[1]) if match else None}
            if operation == "search":
                query = request["query"].strip()
                if not query or len(query) > 200:
                    raise ToolError("Saisis entre 1 et 200 caractères à rechercher.")
                return tools["search_text"].func(query=query)
            if not git_metadata_is_local(ws):
                raise ToolError("Git est disponible pour un dépôt dont le dossier .git est local au projet.")
            return tools["git_inspect"].func(action="status")

    lm = client()
    model = lm.verify_model()
    if operation == "status":
        profile = "personnalisé" if lm.settings.system_prompt else get_profile().name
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
            raise ValueError("Question trop longue ou vide.")
        def approve(tool: str, _args: dict) -> bool:
            return tool != "git_inspect" or git_metadata_is_local(ws)

        result = ReadOnlyAgent(lm, ws, approver=approve, on_event=on_event).run(question)
        return {"answer": result.answer, "stop": result.stopped}
    if operation == "chat":
        messages = request["messages"]
        if not 1 <= len(messages) <= 24 or messages[-1]["role"] != "user":
            raise ValueError("Historique de chat invalide.")
        if any(m["role"] not in ("user", "assistant") or len(m["content"]) > 16000 for m in messages):
            raise ValueError("Message de chat invalide.")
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
                    raise ModelMismatchError("Le flux n’identifie pas le modèle QCE attendu.")
                if not part.content.strip():
                    raise ToolError("Le modèle a renvoyé une réponse vide.")
                return {"answer": part.content, "stop": part.finish_reason}
        raise ToolError("Le flux LM Studio s’est interrompu.")
    raise ValueError("Opération inconnue.")


def main() -> None:
    try:
        raw = sys.stdin.buffer.read(MAX_REQUEST + 1)
        if len(raw) > MAX_REQUEST:
            raise ValueError("Requête trop volumineuse.")
        request = json.loads(raw)
        if request.get("v") != 1:
            raise ValueError("Protocole incompatible.")
        emit("result", data=dispatch(request))
    except ServerUnavailableError:
        emit("error", message="LM Studio est injoignable. Démarre son serveur local, puis réessaie.")
    except RequestTimeoutError:
        emit("error", message="LM Studio a dépassé le délai de réponse.")
    except ModelMismatchError:
        emit("error", message="Le modèle QCE verrouillé est indisponible. Vérifie le modèle chargé dans LM Studio.")
    except ContextOverflowError:
        emit("error", message="Le message dépasse le contexte du modèle. Essaie de le raccourcir.")
    except NetworkPolicyError:
        emit("error", message="Configure une adresse HTTP locale pour LM Studio.")
    except APIError:
        emit("error", message="LM Studio a refusé la requête. Vérifie le modèle et le serveur local.")
    except (ToolError, AccessDenied) as exc:
        emit("error", message=str(exc)[:400])
    except (OSError, ValueError, KeyError, TypeError):
        emit("error", message="La requête locale ou le dossier n’est plus accessible.")


if __name__ == "__main__":
    main()
