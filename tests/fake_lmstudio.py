"""Faux serveur LM Studio local (127.0.0.1, port éphémère) pour tester le client hors ligne."""
from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

MODEL = "qwen2.5-coder-7b-instruct-abliterated"

Route = Callable[["Handler", dict[str, Any]], None]


def lmstudio_models(publisher: str = "nyan-ame", quant: str = "Q4_K_S", ctx: int = 4096) -> dict[str, Any]:
    return {"models": [{
        "type": "llm", "publisher": publisher, "key": MODEL,
        "quantization": {"name": quant, "bits_per_weight": 4},
        "loaded_instances": [{"id": MODEL, "config": {"context_length": ctx}}],
        "max_context_length": 32768, "capabilities": {"trained_for_tool_use": False},
    }]}


def completion(content: str = "OK", model: str = MODEL, prompt_tokens: int = 10, completion_tokens: int = 2) -> dict[str, Any]:
    return {"model": model, "choices": [{"index": 0, "finish_reason": "stop",
            "message": {"role": "assistant", "content": content, "tool_calls": []}}],
            "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens}}


class Handler(BaseHTTPRequestHandler):
    server: "FakeServer"  # type: ignore[assignment]

    def log_message(self, *a: Any) -> None:  # silence
        pass

    def send_json(self, payload: Any, status: int = 200) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_sse(self, chunks: list[dict[str, Any]], delay: float = 0.0) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for c in chunks:
            self.wfile.write(f"data: {json.dumps(c)}\n\n".encode())
            self.wfile.flush()
            if delay:
                time.sleep(delay)
        self.wfile.write(b"data: [DONE]\n\n")

    def _dispatch(self, method: str) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}") if length else {}
        self.server.calls.append({"method": method, "path": self.path, "body": body, "headers": dict(self.headers)})
        route = self.server.routes.get((method, self.path))
        if route is None:
            # Comportement réel observé : HTTP 200 + corps d'erreur.
            self.send_json({"error": f"Unexpected endpoint or method. ({method} {self.path})"})
            return
        route(self, body)

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")


class FakeServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.routes: dict[tuple[str, str], Route] = {}
        self.calls: list[dict[str, Any]] = []
        self.thread = threading.Thread(target=self.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"

    def __enter__(self) -> "FakeServer":
        self.routes.update({
            ("GET", "/v1/models"): lambda h, b: h.send_json({"data": [{"id": MODEL}]}),
            ("GET", "/api/v1/models"): lambda h, b: h.send_json(lmstudio_models()),
            ("POST", "/v1/chat/completions"): lambda h, b: h.send_json(completion()),
        })
        self.thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.shutdown()
        self.server_close()
