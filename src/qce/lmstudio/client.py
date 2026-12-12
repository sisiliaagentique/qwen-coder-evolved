"""Local client for the LM Studio API (stdlib only).

- OpenAI-compatible chat (`/v1/chat/completions`), with or without SSE streaming.
- Model management through the LM Studio REST API (`/api/v1/models`, fallback `/api/v0`).
- Timeouts, limited retry (connection / 429 / 5xx, never after an answer has started),
  explicit errors, context control, identity lock on the abliterated model.
- Logging: metadata only, never message content or tokens.
"""
from __future__ import annotations

import json
import logging
import socket
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.client import HTTPResponse
from pathlib import Path
from typing import Any

from ..config import ModelLock, Settings
from .context import FitResult, Message, TokenEstimator, fit_messages
from .errors import (
    APIError,
    ModelMismatchError,
    NetworkPolicyError,
    RequestTimeoutError,
    ServerUnavailableError,
)

log = logging.getLogger("qce.lmstudio")

RETRYABLE_STATUS = {429, 502, 503, 504}
UNKNOWN_ENDPOINT = "Unexpected endpoint or method"


# --------------------------------------------------------------------------- models


@dataclass(frozen=True)
class ModelInfo:
    key: str
    publisher: str
    quantization: str
    loaded: bool
    loaded_context_length: int | None
    max_context_length: int | None
    trained_for_tool_use: bool | None = None
    adapters: tuple[str, ...] = ()   # active LoRA adapters (llama-server), never merged into the GGUF

    @property
    def label(self) -> str:
        """Model name for reports: the locked id, plus the active adapter(s) if any."""
        return self.key + "".join(f" + LoRA {a}" for a in self.adapters)


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass
class ChatResult:
    content: str
    model: str
    finish_reason: str | None
    usage: Usage
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    latency_s: float = 0.0
    time_to_first_token_s: float | None = None
    dropped_messages: int = 0

    @property
    def tokens_per_second(self) -> float | None:
        """Generation throughput measured client-side, excluding prefill.

        Streaming only: without the time to first token, prefill and decoding would be mixed.
        """
        if self.time_to_first_token_s is None:
            return None
        gen_time = self.latency_s - self.time_to_first_token_s
        # Sample too short = measurement dominated by noise (grouped chunks, clock).
        if self.usage.completion_tokens < 16 or gen_time < 0.25:
            return None
        return self.usage.completion_tokens / gen_time


@dataclass(frozen=True)
class StreamDelta:
    """Text fragment received while streaming."""

    text: str


@dataclass(frozen=True)
class EndpointReport:
    openai: bool
    lmstudio_rest: str | None  # "v1", "v0" or None
    anthropic: bool
    models: list[str]


# --------------------------------------------------------------------------- client


class LMStudioClient:
    def __init__(
        self,
        settings: Settings | None = None,
        lock: ModelLock | None = None,
        enforce_lock: bool = True,
    ) -> None:
        self.settings = settings or Settings.load()
        if not self.settings.is_local() and not self.settings.allow_network:
            raise NetworkPolicyError(
                f"{self.settings.base_url} is not local; set QCE_ALLOW_NETWORK=true "
                "only after explicit consent."
            )
        self.lock = lock
        self.enforce_lock = enforce_lock and lock is not None
        self.estimator = TokenEstimator()
        self._model_info: ModelInfo | None = None

    # ------------------------------------------------------------------ low-level HTTP

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.settings.api_token:
            h["Authorization"] = f"Bearer {self.settings.api_token}"
        return h

    def _open(self, method: str, path: str, body: dict[str, Any] | None, timeout: float) -> HTTPResponse:
        """Opens a request with limited retry. Returns the unread HTTP response."""
        url = self.settings.base_url + path
        data = json.dumps(body).encode("utf-8") if body is not None else None
        attempts = self.settings.max_retries + 1
        last: Exception | None = None
        for attempt in range(attempts):
            req = urllib.request.Request(url, data=data, method=method, headers=self._headers())
            try:
                return urllib.request.urlopen(req, timeout=timeout)  # type: ignore[no-any-return]
            except urllib.error.HTTPError as e:
                try:
                    detail = _error_message(e.read().decode("utf-8", "replace")) or e.reason
                finally:
                    e.close()
                if e.code in RETRYABLE_STATUS and attempt < attempts - 1:
                    last = APIError(str(detail), e.code)
                else:
                    raise APIError(str(detail), e.code) from None
            except (TimeoutError, socket.timeout):
                # No retry on timeout: generation may still be running on the server.
                raise RequestTimeoutError(f"{method} {path}: no response in {timeout:.0f} s") from None
            except urllib.error.URLError as e:
                if isinstance(e.reason, (TimeoutError, socket.timeout)):
                    raise RequestTimeoutError(f"{method} {path}: connection timed out") from None
                last = ServerUnavailableError(
                    f"LM Studio unreachable at {self.settings.base_url} ({e.reason}). "
                    "Check that the local server is running (Developer tab > Status)."
                )
            delay = 0.5 * (2**attempt)
            log.warning("attempt %d/%d failed (%s), retrying in %.1fs", attempt + 1, attempts, last, delay)
            _backoff_sleep(delay)
        assert last is not None
        raise last

    def _json(self, method: str, path: str, body: dict[str, Any] | None = None, timeout: float | None = None) -> Any:
        with self._open(method, path, body, timeout or self.settings.timeout_s) as resp:
            raw = resp.read().decode("utf-8", "replace")
        try:
            payload = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            raise APIError(f"non-JSON response from {path}: {raw[:200]!r}") from None
        # LM Studio sometimes returns HTTP 200 with an error body.
        msg = _error_message(payload)
        if msg:
            raise APIError(msg, 200)
        return payload

    # ------------------------------------------------------------------ discovery

    def list_models(self) -> list[str]:
        data = self._json("GET", "/v1/models", timeout=self.settings.connect_timeout_s * 2)
        return [m["id"] for m in data.get("data", [])]

    def detect_endpoints(self) -> EndpointReport:
        """Detects the APIs actually exposed, without triggering a generation."""
        models = self.list_models()  # raises ServerUnavailableError if the server is stopped
        rest: str | None = None
        for version in ("v1", "v0"):
            try:
                self._json("GET", f"/api/{version}/models", timeout=10)
                rest = version
                break
            except APIError:
                continue
        # An empty POST on an existing endpoint returns a *validation* error,
        # on a missing endpoint "Unexpected endpoint or method".
        anthropic = self._endpoint_exists("/v1/messages")
        return EndpointReport(openai=True, lmstudio_rest=rest, anthropic=anthropic, models=models)

    def _endpoint_exists(self, path: str) -> bool:
        try:
            self._json("POST", path, {}, timeout=10)
            return True
        except APIError as e:
            return UNKNOWN_ENDPOINT not in str(e)

    def model_info(self, model: str | None = None, refresh: bool = False) -> ModelInfo:
        model = model or self.settings.model
        if self._model_info and self._model_info.key == model and not refresh:
            return self._model_info
        if self.settings.backend == "llama-server":
            self._model_info = self._llama_server_info(model)
            return self._model_info
        info: ModelInfo | None = None
        try:
            data = self._json("GET", "/api/v1/models", timeout=10)
            for m in data.get("models", []):
                if m.get("key") == model:
                    inst = m.get("loaded_instances") or []
                    ctx = inst[0].get("config", {}).get("context_length") if inst else None
                    info = ModelInfo(
                        key=model,
                        publisher=m.get("publisher", ""),
                        quantization=(m.get("quantization") or {}).get("name", ""),
                        loaded=bool(inst),
                        loaded_context_length=ctx,
                        max_context_length=m.get("max_context_length"),
                        trained_for_tool_use=(m.get("capabilities") or {}).get("trained_for_tool_use"),
                    )
                    break
        except APIError:
            data = self._json("GET", f"/api/v0/models/{model}", timeout=10)
            info = ModelInfo(
                key=model,
                publisher=data.get("publisher", ""),
                quantization=data.get("quantization", ""),
                loaded=data.get("state") == "loaded",
                loaded_context_length=data.get("loaded_context_length"),
                max_context_length=data.get("max_context_length"),
            )
        if info is None:
            raise APIError(f"model \"{model}\" not found in LM Studio")
        self._model_info = info
        return info

    def _llama_server_info(self, model: str) -> ModelInfo:
        """llama-server: identity from the file it actually loaded (`/props`), adapters from `/lora-adapters`.

        Publisher and quantization are only granted if that file is the locked GGUF itself; otherwise they stay
        empty and `verify_model` refuses. An adapter is reported, never hidden: it is the switchable layer.
        """
        props = self._json("GET", "/props", timeout=10)
        path = str(props.get("model_path", ""))
        n_ctx = (props.get("default_generation_settings") or {}).get("n_ctx")
        try:
            loras = self._json("GET", "/lora-adapters", timeout=10)
        except APIError:
            loras = []
        active = tuple(Path(str(a.get("path", "?"))).parent.name or str(a.get("path"))
                       for a in loras if isinstance(a, dict) and float(a.get("scale") or 0) != 0)
        ok = self.lock is not None and self.lock.matches_file(path)
        return ModelInfo(
            key=model,
            publisher=self.lock.publisher if ok and self.lock else "",
            quantization=self.lock.quantization if ok and self.lock else f"file {Path(path).name or '?'}",
            loaded=bool(path),
            loaded_context_length=int(n_ctx) if n_ctx else None,
            max_context_length=None,
            adapters=active,
        )

    def verify_model(self) -> ModelInfo:
        """Checks that the configured model is the locked abliterated model."""
        info = self.model_info(refresh=True)
        if self.enforce_lock and self.lock is not None:
            problems = []
            if info.key != self.lock.api_model_id:
                problems.append(f"id {info.key!r} ≠ {self.lock.api_model_id!r}")
            if info.publisher != self.lock.publisher:
                problems.append(f"publisher {info.publisher!r} ≠ {self.lock.publisher!r}")
            if info.quantization != self.lock.quantization:
                problems.append(f"quantization {info.quantization!r} ≠ {self.lock.quantization!r}")
            if problems:
                raise ModelMismatchError("model does not match the lock: " + ", ".join(problems))
        return info

    def embed(self, texts: list[str], model: str = "text-embedding-nomic-embed-text-v1.5", batch: int = 32) -> list[list[float]]:
        """Local embeddings (`/v1/embeddings`). Separate embedding model: the abliterated (chat) lock does not
        apply to it; the network policy (localhost only) does."""
        out: list[list[float]] = []
        for i in range(0, len(texts), batch):
            part = texts[i:i + batch]
            data = self._json("POST", "/v1/embeddings", {"model": model, "input": part})
            items = sorted(data.get("data", []), key=lambda d: d.get("index", 0))
            if len(items) != len(part):
                raise APIError(f"embeddings: {len(items)} vectors received for {len(part)} texts")
            out.extend(it["embedding"] for it in items)
        return out

    def context_length(self) -> int:
        info = self.model_info()
        return info.loaded_context_length or 4096  # 4096 = LM Studio default, conservative

    # ------------------------------------------------------------------ chat

    def _build_body(self, messages: list[Message], stream: bool, params: dict[str, Any]) -> tuple[dict[str, Any], FitResult]:
        s = self.settings
        fit = fit_messages(messages, self.context_length(), int(params.pop("max_tokens", s.max_tokens)),
                           self.estimator, tools=params.get("tools"))
        body: dict[str, Any] = {
            "model": s.model,
            "messages": fit.messages,
            "temperature": s.temperature,
            "top_p": s.top_p,
            "min_p": s.min_p,
            "max_tokens": fit.max_tokens,
            "stream": stream,
        }
        if stream:
            body["stream_options"] = {"include_usage": True}
        body.update({k: v for k, v in params.items() if v is not None})
        return body, fit

    def _check_served_model(self, served: str | None) -> None:
        if self.enforce_lock and served and self.lock and served != self.lock.api_model_id:
            raise ModelMismatchError(
                f"answer served by {served!r} instead of {self.lock.api_model_id!r}: answer rejected"
            )

    def chat(self, messages: list[Message], **params: Any) -> ChatResult:
        """Non-streamed chat request. `params`: temperature, max_tokens, seed, tools…"""
        body, fit = self._build_body(messages, stream=False, params=params)
        t0 = time.perf_counter()
        data = self._json("POST", "/v1/chat/completions", body)
        latency = time.perf_counter() - t0
        self._check_served_model(data.get("model"))
        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        u = data.get("usage") or {}
        result = ChatResult(
            content=msg.get("content") or "",
            model=data.get("model", ""),
            finish_reason=choice.get("finish_reason"),
            usage=Usage(u.get("prompt_tokens", 0), u.get("completion_tokens", 0)),
            tool_calls=msg.get("tool_calls") or [],
            latency_s=latency,
            dropped_messages=fit.dropped,
        )
        self._after(fit, result, stream=False, tools=body.get("tools"))
        return result

    def chat_stream(self, messages: list[Message], **params: Any) -> Iterator[StreamDelta | ChatResult]:
        """SSE streaming. Yields `StreamDelta` items, then a final `ChatResult`.

        Interrupting the iteration (Ctrl-C, `close()`) closes the connection, which
        asks LM Studio to stop generating.
        """
        body, fit = self._build_body(messages, stream=True, params=params)
        t0 = time.perf_counter()
        resp = self._open("POST", "/v1/chat/completions", body, self.settings.timeout_s)
        parts: list[str] = []
        tool_calls: dict[int, dict[str, Any]] = {}
        usage = Usage()
        finish: str | None = None
        served: str | None = None
        ttft: float | None = None
        try:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                try:
                    chunk = json.loads(payload)
                except json.JSONDecodeError:
                    continue
                err = _error_message(chunk)
                if err:
                    raise APIError(err, 200)
                if served is None and chunk.get("model"):
                    served = chunk["model"]
                    self._check_served_model(served)
                if chunk.get("usage"):
                    usage = Usage(chunk["usage"].get("prompt_tokens", 0), chunk["usage"].get("completion_tokens", 0))
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    if choice.get("finish_reason"):
                        finish = choice["finish_reason"]
                    for tc in delta.get("tool_calls") or []:
                        slot = tool_calls.setdefault(tc.get("index", 0), {"type": "function", "function": {"name": "", "arguments": ""}})
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        slot["function"]["name"] += fn.get("name") or ""
                        slot["function"]["arguments"] += fn.get("arguments") or ""
                    text = delta.get("content")
                    if text:
                        if ttft is None:
                            ttft = time.perf_counter() - t0
                        parts.append(text)
                        yield StreamDelta(text)
        except (TimeoutError, socket.timeout):
            raise RequestTimeoutError(f"stream interrupted: nothing received for {self.settings.timeout_s:.0f} s") from None
        finally:
            resp.close()
        result = ChatResult(
            content="".join(parts),
            model=served or "",
            finish_reason=finish,
            usage=usage,
            tool_calls=[tool_calls[i] for i in sorted(tool_calls)],
            latency_s=time.perf_counter() - t0,
            time_to_first_token_s=ttft,
            dropped_messages=fit.dropped,
        )
        self._after(fit, result, stream=True, tools=body.get("tools"))
        yield result

    def _after(self, fit: FitResult, result: ChatResult, stream: bool, tools: list[dict[str, Any]] | None = None) -> None:
        if result.usage.prompt_tokens:
            self.estimator.calibrate(fit.messages, result.usage.prompt_tokens, tools)
        # Metadata only: no prompt, no answer, no authentication token.
        log.info(
            "chat stream=%s model=%s msgs=%d dropped=%d est_prompt=%d prompt=%d completion=%d "
            "finish=%s latency=%.2fs ttft=%s tok/s=%s",
            stream, result.model, len(fit.messages), fit.dropped, fit.estimated_prompt_tokens,
            result.usage.prompt_tokens, result.usage.completion_tokens, result.finish_reason,
            result.latency_s,
            f"{result.time_to_first_token_s:.2f}s" if result.time_to_first_token_s is not None else "-",
            f"{result.tokens_per_second:.1f}" if result.tokens_per_second else "-",
        )


def _backoff_sleep(seconds: float) -> None:
    """Pause between two attempts (isolated so tests can disable it)."""
    time.sleep(seconds)


def _error_message(payload: Any) -> str | None:
    """Extracts an error message from the OpenAI, Anthropic or LM Studio formats."""
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError:
            return payload[:300] or None
    if not isinstance(payload, dict) or "error" not in payload:
        return None
    err = payload["error"]
    if isinstance(err, dict):
        return str(err.get("message") or err)
    return str(err)
