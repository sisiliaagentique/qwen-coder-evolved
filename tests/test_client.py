"""Offline tests of the LM Studio client (fake local server)."""
from __future__ import annotations

import io
import logging
import socket
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fake_lmstudio import MODEL, FakeServer, Handler, completion, lmstudio_models  # noqa: E402

from qce.config import ModelLock, Settings  # noqa: E402
from qce.lmstudio import (  # noqa: E402
    APIError,
    ChatResult,
    LMStudioClient,
    ModelMismatchError,
    NetworkPolicyError,
    RequestTimeoutError,
    ServerUnavailableError,
    StreamDelta,
)

LOCK = ModelLock(api_model_id=MODEL, publisher="nyan-ame", quantization="Q4_K_S")
USER = [{"role": "user", "content": "hi"}]


def _close_qce_handlers() -> None:
    root = logging.getLogger("qce")
    for h in list(root.handlers):
        root.removeHandler(h)
        h.close()


def make_client(url: str, **kw: Any) -> LMStudioClient:
    enforce = kw.pop("enforce_lock", True)
    s = replace(Settings(), base_url=url, timeout_s=kw.pop("timeout_s", 5), max_retries=kw.pop("max_retries", 2),
                log_dir=Path(tempfile.mkdtemp()), **kw)
    return LMStudioClient(s, lock=LOCK, enforce_lock=enforce)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@mock.patch("qce.lmstudio.client._backoff_sleep", lambda s: None)  # no real backoff wait
class ClientTests(unittest.TestCase):
    def test_list_and_detect_endpoints(self) -> None:
        with FakeServer() as srv:
            c = make_client(srv.url)
            ep = c.detect_endpoints()
            self.assertEqual(ep.models, [MODEL])
            self.assertEqual(ep.lmstudio_rest, "v1")
            self.assertFalse(ep.anthropic)  # missing route -> "Unexpected endpoint"
            srv.routes[("POST", "/v1/messages")] = lambda h, b: h.send_json(
                {"type": "error", "error": {"type": "invalid_request_error", "message": "max_tokens: Required"}}, 400)
            self.assertTrue(c.detect_endpoints().anthropic)

    def test_chat_basic_and_params(self) -> None:
        with FakeServer() as srv:
            r = make_client(srv.url).chat(USER, seed=7, temperature=0)
            self.assertEqual(r.content, "OK")
            self.assertEqual(r.usage.total_tokens, 12)
            body = srv.calls[-1]["body"]
            self.assertEqual(body["model"], MODEL)
            self.assertEqual(body["seed"], 7)
            self.assertEqual(body["temperature"], 0)
            self.assertEqual(body["min_p"], 0.05)
            self.assertNotIn("system", [m["role"] for m in body["messages"]])  # no system message injected

    def test_http_200_with_error_body(self) -> None:
        with FakeServer() as srv:
            srv.routes[("POST", "/v1/chat/completions")] = lambda h, b: h.send_json({"error": "'messages' field is required"})
            with self.assertRaisesRegex(APIError, "messages"):
                make_client(srv.url).chat(USER)

    def test_retry_then_success(self) -> None:
        with FakeServer() as srv:
            state = {"n": 0}

            def flaky(h: Handler, b: dict[str, Any]) -> None:
                state["n"] += 1
                if state["n"] < 3:
                    h.send_json({"error": "busy"}, 503)
                else:
                    h.send_json(completion("ok after retry"))

            srv.routes[("POST", "/v1/chat/completions")] = flaky
            self.assertEqual(make_client(srv.url).chat(USER).content, "ok after retry")
            self.assertEqual(state["n"], 3)

    def test_retry_limited(self) -> None:
        with FakeServer() as srv:
            srv.routes[("POST", "/v1/chat/completions")] = lambda h, b: h.send_json({"error": "busy"}, 503)
            with self.assertRaises(APIError) as cm:
                make_client(srv.url, max_retries=1).chat(USER)
            self.assertEqual(cm.exception.status, 503)
            self.assertEqual(sum(1 for c in srv.calls if c["path"] == "/v1/chat/completions"), 2)

    def test_no_retry_on_400(self) -> None:
        with FakeServer() as srv:
            srv.routes[("POST", "/v1/chat/completions")] = lambda h, b: h.send_json({"error": {"message": "bad"}}, 400)
            with self.assertRaisesRegex(APIError, "bad"):
                make_client(srv.url).chat(USER)
            self.assertEqual(sum(1 for c in srv.calls if c["path"] == "/v1/chat/completions"), 1)

    def test_server_unavailable(self) -> None:
        c = make_client(f"http://127.0.0.1:{free_port()}", max_retries=1)
        with self.assertRaisesRegex(ServerUnavailableError, "unreachable"):
            c.list_models()

    def test_timeout_not_retried(self) -> None:
        with FakeServer() as srv:
            srv.routes[("POST", "/v1/chat/completions")] = lambda h, b: (time.sleep(1.5), h.send_json(completion()))  # type: ignore[func-returns-value]
            c = make_client(srv.url, timeout_s=0.5)
            c.model_info()
            with self.assertRaises(RequestTimeoutError):
                c.chat(USER)
            self.assertEqual(sum(1 for c_ in srv.calls if c_["path"] == "/v1/chat/completions"), 1)

    def test_network_policy(self) -> None:
        with self.assertRaises(NetworkPolicyError):
            make_client("http://example.com:1234")
        make_client("http://example.com:1234", allow_network=True)  # explicitly allowed

    def test_auth_header_only_when_token(self) -> None:
        with FakeServer() as srv:
            make_client(srv.url).list_models()
            self.assertNotIn("Authorization", srv.calls[-1]["headers"])
            make_client(srv.url, api_token="sk-test").list_models()
            self.assertEqual(srv.calls[-1]["headers"]["Authorization"], "Bearer sk-test")


@mock.patch("qce.lmstudio.client._backoff_sleep", lambda s: None)
class AbliteratedLockTests(unittest.TestCase):
    """Directive #1: never silently work with another model."""

    def test_verify_model_ok(self) -> None:
        with FakeServer() as srv:
            info = make_client(srv.url).verify_model()
            self.assertEqual((info.publisher, info.quantization, info.loaded_context_length), ("nyan-ame", "Q4_K_S", 4096))

    def test_verify_model_wrong_publisher_or_quant(self) -> None:
        for pub, quant in (("qwen", "Q4_K_S"), ("nyan-ame", "Q8_0")):
            with FakeServer() as srv:
                srv.routes[("GET", "/api/v1/models")] = lambda h, b, p=pub, q=quant: h.send_json(lmstudio_models(p, q))
                with self.assertRaises(ModelMismatchError):
                    make_client(srv.url).verify_model()
                make_client(srv.url, enforce_lock=False).verify_model()  # explicit opt-out

    def test_response_from_other_model_rejected(self) -> None:
        # LM Studio silently replaces an unknown id with the loaded model.
        with FakeServer() as srv:
            srv.routes[("POST", "/v1/chat/completions")] = lambda h, b: h.send_json(completion(model="qwen2.5-coder-7b-instruct"))
            with self.assertRaises(ModelMismatchError):
                make_client(srv.url).chat(USER)

    def test_stream_from_other_model_rejected(self) -> None:
        with FakeServer() as srv:
            srv.routes[("POST", "/v1/chat/completions")] = lambda h, b: h.send_sse(
                [{"model": "other", "choices": [{"delta": {"content": "x"}}]}])
            with self.assertRaises(ModelMismatchError):
                list(make_client(srv.url).chat_stream(USER))


@mock.patch("qce.lmstudio.client._backoff_sleep", lambda s: None)
class LlamaServerLockTests(unittest.TestCase):
    """llama-server backend: the locked GGUF is identified by the file actually loaded; adapters are reported."""

    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp())
        self.gguf = self.dir / "locked.gguf"
        self.gguf.write_bytes(b"GGUF" + b"\0" * 60)
        self.lock = ModelLock(api_model_id=MODEL, publisher="nyan-ame", quantization="Q4_K_S",
                              gguf_path=str(self.gguf), size_bytes=64)

    def client(self, srv: FakeServer, model_path: Path, loras: list[dict[str, Any]] | None = None) -> LMStudioClient:
        srv.routes[("GET", "/props")] = lambda h, b: h.send_json(
            {"model_path": str(model_path), "default_generation_settings": {"n_ctx": 8192}})
        if loras is not None:
            srv.routes[("GET", "/lora-adapters")] = lambda h, b: h.send_json(loras)
        s = replace(Settings(), base_url=srv.url, backend="llama-server", timeout_s=5, log_dir=self.dir)
        return LMStudioClient(s, lock=self.lock)

    def test_locked_file_without_adapter(self) -> None:
        with FakeServer() as srv:
            info = self.client(srv, self.gguf, loras=[]).verify_model()
        self.assertEqual((info.publisher, info.quantization, info.loaded_context_length), ("nyan-ame", "Q4_K_S", 8192))
        self.assertEqual((info.adapters, info.label), ((), MODEL))

    def test_adapter_reported_only_when_applied(self) -> None:
        loras = [{"id": 0, "path": "/x/training/adapters/selfdistill-v1/adapter.gguf", "scale": 1.0},
                 {"id": 1, "path": "/x/training/adapters/off/adapter.gguf", "scale": 0.0}]
        with FakeServer() as srv:
            info = self.client(srv, self.gguf, loras=loras).verify_model()
        self.assertEqual(info.adapters, ("selfdistill-v1",))
        self.assertEqual(info.label, MODEL + " + LoRA selfdistill-v1")

    def test_other_file_refused(self) -> None:
        other = self.dir / "merged.gguf"
        other.write_bytes(self.gguf.read_bytes())          # same size, different file: still refused
        changed = self.dir / "copy" / "locked.gguf"
        changed.parent.mkdir()
        changed.write_bytes(b"GGUF")
        for path in (other, changed, self.dir / "missing.gguf"):
            with FakeServer() as srv, self.assertRaises(ModelMismatchError):
                self.client(srv, path, loras=[]).verify_model()

    def test_locked_path_with_wrong_size_refused(self) -> None:
        self.gguf.write_bytes(b"GGUF")                     # the locked file itself, but modified
        with FakeServer() as srv, self.assertRaises(ModelMismatchError):
            self.client(srv, self.gguf, loras=[]).verify_model()

    def test_unknown_backend_rejected(self) -> None:
        with mock.patch.dict("os.environ", {"QCE_BACKEND": "ollama"}), self.assertRaises(ValueError):
            Settings.load(env_file=self.dir / "none.env")


@mock.patch("qce.lmstudio.client._backoff_sleep", lambda s: None)
class StreamingTests(unittest.TestCase):
    def test_stream_text_and_usage(self) -> None:
        chunks = [{"model": MODEL, "choices": [{"delta": {"content": t}}]} for t in ("Hel", "lo", " !")]
        chunks.append({"model": MODEL, "choices": [{"delta": {}, "finish_reason": "stop"}]})
        chunks.append({"model": MODEL, "choices": [], "usage": {"prompt_tokens": 20, "completion_tokens": 30}})
        with FakeServer() as srv:
            srv.routes[("POST", "/v1/chat/completions")] = lambda h, b: h.send_sse(chunks, delay=0.15)
            events = list(make_client(srv.url).chat_stream(USER))
            self.assertTrue(srv.calls[-1]["body"]["stream"])
            self.assertEqual(srv.calls[-1]["body"]["stream_options"], {"include_usage": True})
        deltas = [e.text for e in events if isinstance(e, StreamDelta)]
        final = events[-1]
        self.assertIsInstance(final, ChatResult)
        assert isinstance(final, ChatResult)
        self.assertEqual(deltas, ["Hel", "lo", " !"])
        self.assertEqual(final.content, "Hello !")
        self.assertEqual((final.usage.prompt_tokens, final.usage.completion_tokens), (20, 30))
        self.assertEqual(final.finish_reason, "stop")
        self.assertIsNotNone(final.time_to_first_token_s)
        self.assertIsNotNone(final.tokens_per_second)

    def test_stream_tool_calls_merged(self) -> None:
        chunks = [
            {"model": MODEL, "choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "get_time", "arguments": ""}}]}}]},
            {"model": MODEL, "choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "{\"city\":"}}]}}]},
            {"model": MODEL, "choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "\"Paris\"}"}}]}, "finish_reason": "tool_calls"}]},
        ]
        with FakeServer() as srv:
            srv.routes[("POST", "/v1/chat/completions")] = lambda h, b: h.send_sse(chunks)
            final = list(make_client(srv.url).chat_stream(USER))[-1]
        assert isinstance(final, ChatResult)
        self.assertEqual(final.tool_calls, [{"type": "function", "id": "c1", "function": {"name": "get_time", "arguments": "{\"city\":\"Paris\"}"}}])
        self.assertEqual(final.finish_reason, "tool_calls")

    def test_stream_error_chunk(self) -> None:
        with FakeServer() as srv:
            srv.routes[("POST", "/v1/chat/completions")] = lambda h, b: h.send_sse([{"error": {"message": "model crashed"}}])
            with self.assertRaisesRegex(APIError, "model crashed"):
                list(make_client(srv.url).chat_stream(USER))


@mock.patch("qce.lmstudio.client._backoff_sleep", lambda s: None)
class LoggingTests(unittest.TestCase):
    def test_logs_contain_no_content_nor_token(self) -> None:
        from qce.logging_setup import setup_logging

        root = logging.getLogger("qce")
        for h in list(root.handlers):
            root.removeHandler(h)
        log_dir = Path(tempfile.mkdtemp())
        setup_logging(log_dir, "DEBUG")
        secret_prompt = "ULTRA_SECRET_PASSWORD_42"
        try:
            with FakeServer() as srv:
                srv.routes[("POST", "/v1/chat/completions")] = lambda h, b: h.send_json(completion("REPONSE_PRIVEE_99"))
                make_client(srv.url, api_token="sk-should-not-leak").chat([{"role": "user", "content": secret_prompt}])
            logging.getLogger("qce.test").info("header Authorization: Bearer sk-should-not-leak")
            for h in root.handlers:
                h.flush()
            text = (log_dir / "qce.log").read_text()
            self.assertIn("chat stream=False", text)
            self.assertNotIn(secret_prompt, text)
            self.assertNotIn("REPONSE_PRIVEE_99", text)
            self.assertNotIn("sk-should-not-leak", text)
        finally:
            for h in list(root.handlers):
                root.removeHandler(h)
                h.close()


@mock.patch("qce.lmstudio.client._backoff_sleep", lambda s: None)
class CLITests(unittest.TestCase):
    def test_chat_one_shot_no_stream(self) -> None:
        from qce import cli

        with FakeServer() as srv:
            srv.routes[("POST", "/v1/chat/completions")] = lambda h, b: h.send_json(completion("print('hi')"))
            env = {"LMSTUDIO_BASE_URL": srv.url, "QCE_LOG_DIR": tempfile.mkdtemp()}
            out = io.StringIO()
            with mock.patch.dict("os.environ", env), redirect_stdout(out):
                code = cli.main(["chat", "--no-stream", "write hello world"])
        self.assertEqual(code, 0)
        self.assertIn("print('hi')", out.getvalue())
        _close_qce_handlers()

    def test_cli_reports_server_down(self) -> None:
        from qce import cli

        env = {"LMSTUDIO_BASE_URL": f"http://127.0.0.1:{free_port()}", "QCE_LOG_DIR": tempfile.mkdtemp(), "QCE_MAX_RETRIES": "0"}
        with mock.patch.dict("os.environ", env), redirect_stdout(io.StringIO()), mock.patch("sys.stderr", new=io.StringIO()) as err:
            code = cli.main(["check"])
        self.assertEqual(code, 2)
        self.assertIn("ServerUnavailableError", err.getvalue())
        _close_qce_handlers()


if __name__ == "__main__":
    unittest.main()
