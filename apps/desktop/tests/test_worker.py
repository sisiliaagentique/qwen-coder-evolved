"""Desktop JSONL contract exercised through the real worker process."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

DESKTOP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DESKTOP.parents[1] / "tests"))
from fake_lmstudio import MODEL, FakeServer, completion, lmstudio_models

WORKER = DESKTOP / "bridge" / "worker.py"


def invoke(op, *, url="http://127.0.0.1:1234", root=None, **args):
    request = {"v": 1, "op": op, **args}
    if root is not None:
        root = root.resolve()
        metadata = root.stat()
        request.update(root=str(root), device=metadata.st_dev, inode=metadata.st_ino)
    env = dict(os.environ)
    env.update(LMSTUDIO_BASE_URL=url, LMSTUDIO_MODEL=MODEL, LMSTUDIO_API_TOKEN="",
               QCE_TIMEOUT_S="2", QCE_SYSTEM_PROMPT="")
    process = subprocess.run(
        [sys.executable, "-I", "-B", str(WORKER)], env=env,
        input=json.dumps(request), text=True, capture_output=True, check=True, timeout=15,
    )
    frames = [json.loads(line) for line in process.stdout.splitlines()]
    assert all(frame["v"] == 1 for frame in frames), frames
    return frames


class WorkerTest(unittest.TestCase):
    def test_explorer_uses_project_boundaries_and_reads_only_on_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project"
            root.mkdir()
            (root / "code.py").write_text("answer = 42\n" * 110)
            (root / ".env").write_text("SECRET=MUST_NOT_LEAK\n")
            (root / ".git").mkdir()
            (root / ".git" / "config").write_text("MUST_NOT_LEAK\n")
            outside = Path(tmp) / "outside.txt"
            outside.write_text("MUST_NOT_LEAK\n")
            (root / "link").symlink_to(outside)
            (root / "alias").symlink_to(root / ".env")

            listing = invoke("list", root=root, path=".")[-1]["data"]
            self.assertEqual([entry["path"] for entry in listing["entries"]], ["code.py"])
            self.assertNotIn("answer = 42", str(listing))
            first = invoke("read", root=root, path="code.py", line=1)[-1]["data"]
            self.assertIn("answer = 42", first["text"])
            self.assertEqual(first["nextLine"], 81)
            self.assertIsNone(invoke("read", root=root, path="code.py", line=81)[-1]["data"]["nextLine"])
            for path in (".env", "../outside.txt", str(outside), "link", "alias", ".git/config"):
                with self.subTest(path=path):
                    frame = invoke("read", root=root, path=path, line=1)[-1]
                    self.assertEqual(frame["kind"], "error")
                    self.assertNotIn("MUST_NOT_LEAK", str(frame))
            self.assertNotIn("MUST_NOT_LEAK", invoke("search", root=root, query="answer")[-1]["data"])

    def test_git_status_and_benchmark_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            (root / "code.py").touch()
            frame = invoke("git", root=root)[-1]
            self.assertEqual(frame["kind"], "result")
            self.assertIn("?? code.py", frame["data"])
        reports = invoke("reports")[-1]["data"]
        self.assertTrue(reports)
        self.assertTrue(all(row["source"].endswith("/results.json") for row in reports))
        self.assertTrue(all(row["passed"] <= row["total"] for row in reports))

    def test_chat_stream_and_locked_model(self):
        with FakeServer() as server:
            def stream(handler, body):
                self.assertTrue(body["stream"])
                self.assertEqual(body["messages"][-1]["content"], "Hello")
                handler.send_sse([
                    {"model": MODEL, "choices": [{"index": 0, "delta": {"content": "Hel"}}]},
                    {"model": MODEL, "choices": [{"index": 0, "delta": {"content": "lo"}, "finish_reason": "stop"}]},
                ])

            server.routes["POST", "/v1/chat/completions"] = stream
            messages = [{"role": "user", "content": "Hello"}]
            frames = invoke("chat", url=server.url, messages=messages)
            self.assertEqual([frame["kind"] for frame in frames], ["delta", "delta", "result"])
            self.assertEqual(frames[-1]["data"]["answer"], "Hello")
            status = invoke("status", url=server.url)[-1]["data"]
            self.assertTrue(status["loaded"])
            self.assertEqual(status["profile"], "code")

            server.routes["GET", "/api/v1/models"] = lambda h, _: h.send_json(lmstudio_models(publisher="other"))
            self.assertEqual(invoke("chat", url=server.url, messages=messages)[-1]["kind"], "error")

    def test_agent_events_report_success_refusal_and_repeat_without_arguments(self):
        with tempfile.TemporaryDirectory() as tmp, FakeServer() as server:
            root = Path(tmp)
            (root / "code.py").write_text("answer = 42\n")
            (root / ".env").write_text("MUST_NOT_LEAK\n")
            requests = []

            def agent(handler, body):
                requests.append(body)
                if len(requests) == 1:
                    payload = completion("")
                    payload["choices"][0]["message"]["tool_calls"] = [
                        {"id": f"test-{index}", "type": "function",
                         "function": {"name": "read_file", "arguments": json.dumps({"path": path})}}
                        for index, path in enumerate(("code.py", "code.py", ".env"))
                    ]
                    handler.send_json(payload)
                else:
                    handler.send_json(completion("The value read is 42."))

            server.routes["POST", "/v1/chat/completions"] = agent
            frames = invoke("agent", url=server.url, root=root, run_id="test", question="Read code.py and give the value.")
            self.assertEqual(frames[-1]["data"]["answer"], "The value read is 42.")
            events = [frame["event"] for frame in frames if frame["kind"] == "tool"]
            self.assertEqual([event["decision"] for event in events], ["allowed", "repeated", "denied"])
            self.assertNotIn(".env", str(events))
            self.assertNotIn("MUST_NOT_LEAK", str(requests))
            self.assertIn("answer = 42", str(requests[-1]))

    def test_unavailable_and_redirect_to_another_listener_are_rejected(self):
        with FakeServer() as first, FakeServer() as second:
            def redirect(handler, _body):
                handler.send_response(307)
                handler.send_header("Location", second.url + "/api/v1/models")
                handler.end_headers()

            first.routes["GET", "/api/v1/models"] = redirect
            self.assertEqual(invoke("status", url=first.url)[-1]["kind"], "error")
            self.assertEqual(second.calls, [])
            formerly_running = second.url
        self.assertIn("unreachable", invoke("status", url=formerly_running)[-1]["message"])
        self.assertIn("local", invoke("status", url="http://192.0.2.1")[-1]["message"])


if __name__ == "__main__":
    unittest.main()
