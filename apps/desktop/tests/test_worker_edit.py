"""Mode édition du bureau : chaque écriture passe par une trame `approval` et une décision humaine explicite.

Exécute le vrai `worker.py` contre un faux serveur LM Studio (déterministe, hors ligne).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

DESKTOP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DESKTOP.parents[1] / "tests"))
from fake_lmstudio import MODEL, FakeServer, completion  # noqa: E402

WORKER = DESKTOP / "bridge" / "worker.py"


def tool_call(name: str, **args: Any) -> dict[str, Any]:
    return {"model": MODEL, "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
        "role": "assistant", "content": "", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5}}


def scripted(server: FakeServer, replies: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Le faux modèle renvoie les réponses dans l'ordre et mémorise les requêtes (outils proposés)."""
    seen: list[dict[str, Any]] = []

    def route(handler: Any, body: dict[str, Any]) -> None:
        seen.append(body)
        handler.send_json(replies.pop(0) if replies else completion("terminé"))

    server.routes[("POST", "/v1/chat/completions")] = route
    return seen


def run(server: FakeServer, root: Path, decisions: list[Any], **request: Any) -> list[dict[str, Any]]:
    """Lance le worker, répond aux trames `approval` avec `decisions` (None = fermer le canal)."""
    st = root.stat()
    env = dict(os.environ, LMSTUDIO_BASE_URL=server.url, LMSTUDIO_MODEL=MODEL, LMSTUDIO_API_TOKEN="",
               QCE_TIMEOUT_S="5", QCE_SYSTEM_PROMPT="")
    proc = subprocess.Popen([sys.executable, "-I", "-B", str(WORKER)], env=env, text=True,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    assert proc.stdin and proc.stdout
    proc.stdin.write(json.dumps({"v": 1, "op": "agent", "run_id": "t", "root": str(root), "device": st.st_dev,
                                 "inode": st.st_ino, **request}) + "\n")
    proc.stdin.flush()
    frames = []
    for line in proc.stdout:
        frame = json.loads(line)
        frames.append(frame)
        if frame["kind"] == "approval":
            decision = decisions.pop(0)
            if decision is None:
                proc.stdin.close()
            else:
                proc.stdin.write(json.dumps({"v": 1, "kind": "decision", **decision}) + "\n")
                proc.stdin.flush()
        if frame["kind"] in ("result", "error"):
            break
    proc.wait(timeout=30)
    return frames


class EditModeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve() / "projet"
        self.root.mkdir()
        self.base = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_approved_write_creates_file_and_is_undoable(self) -> None:
        with FakeServer() as srv:
            scripted(srv, [tool_call("create_file", path="notes.txt", content="Bonjour\n"), completion("Fichier créé.")])
            frames = run(srv, self.root, [{"id": 1, "approve": True, "comment": ""}], question="Crée notes.txt",
                         mode="edit")
        approval = next(f["request"] for f in frames if f["kind"] == "approval")
        self.assertEqual((approval["kind"], approval["path"]), ("write", "notes.txt"))
        self.assertIn("+Bonjour", approval["diff"])
        result = frames[-1]["data"]
        self.assertEqual((result["mode"], [c["path"] for c in result["changes"]]), ("edit", ["notes.txt"]))
        self.assertEqual((self.root / "notes.txt").read_text(), "Bonjour\n")

    def test_refused_closed_or_mismatched_decision_writes_nothing(self) -> None:
        for decision in ({"id": 1, "approve": False, "comment": "non"}, None, {"id": 99, "approve": True, "comment": ""},
                         {"id": 1, "approve": "true", "comment": ""}):
            with FakeServer() as srv:
                scripted(srv, [tool_call("create_file", path="x.txt", content="x"), completion("ok")])
                frames = run(srv, self.root, [decision], question="Crée x.txt", mode="edit")
            self.assertEqual(frames[-1]["kind"], "result", decision)
            self.assertFalse((self.root / "x.txt").exists(), decision)

    def test_read_mode_exposes_no_write_tool(self) -> None:
        with FakeServer() as srv:
            seen = scripted(srv, [completion("Lecture seule.")])
            run(srv, self.root, [], question="Crée x.txt")
        tools = {t["function"]["name"] for t in seen[0].get("tools", [])}
        self.assertFalse(tools & {"create_file", "edit_file", "run_command"})
        self.assertIn("read_file", tools)

    def test_edit_mode_tools_and_commands_flag(self) -> None:
        with FakeServer() as srv:
            seen = scripted(srv, [completion("ok"), completion("ok")])
            run(srv, self.root, [], question="q", mode="edit")
            run(srv, self.root, [], question="q", mode="edit", commands=True)
        first = {t["function"]["name"] for t in seen[0]["tools"]}
        second = {t["function"]["name"] for t in seen[1]["tools"]}
        self.assertTrue({"create_file", "edit_file", "replace_lines"} <= first)
        self.assertNotIn("run_command", first)
        self.assertIn("run_command", second)

    def test_unknown_mode_rejected(self) -> None:
        with FakeServer() as srv:
            frames = run(srv, self.root, [], question="q", mode="admin")
        self.assertEqual(frames[-1]["kind"], "error")


if __name__ == "__main__":
    unittest.main()
