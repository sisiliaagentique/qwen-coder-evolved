"""Context window control.

LM Studio exposes no tokenization endpoint in its OpenAI-compatible API,
so we estimate client-side (conservatively), then recalibrate the estimate on the
exact `usage.prompt_tokens` returned by the server after each request.
"""
from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass
from typing import Any

from .errors import ContextOverflowError

log = logging.getLogger("qce.context")

Message = dict[str, Any]

# ChatML template overhead per message (<|im_start|>role\n … <|im_end|>\n).
PER_MESSAGE_OVERHEAD = 5
# Implicit system prefix added by the Qwen template when no system message is given.
TEMPLATE_BASE_OVERHEAD = 30
# Hermes preamble "# Tools … <tools></tools> … <tool_call>" (measured ≈ 120-150 tokens).
TOOLS_PREAMBLE = 150
MAX_FACTOR = 3.0


@dataclass
class TokenEstimator:
    """Conservative estimate: ~3 UTF-8 bytes per token, recalibrated on real measurements."""

    bytes_per_token: float = 3.0
    factor: float = 1.0

    def raw(self, messages: list[Message], tools: list[dict[str, Any]] | None = None) -> int:
        total = TEMPLATE_BASE_OVERHEAD
        if tools:
            # The Hermes template adds a preamble + the JSON of the tool schemas.
            total += TOOLS_PREAMBLE + math.ceil(len(json.dumps(tools, ensure_ascii=False).encode("utf-8")) / self.bytes_per_token)
        for m in messages:
            content = m.get("content") or ""
            if not isinstance(content, str):
                content = str(content)
            total += PER_MESSAGE_OVERHEAD + math.ceil(len(content.encode("utf-8")) / self.bytes_per_token)
            if m.get("tool_calls"):
                # Tool calls (name + JSON arguments) are part of the prompt sent back to the model.
                total += math.ceil(len(json.dumps(m["tool_calls"], ensure_ascii=False).encode("utf-8")) / self.bytes_per_token)
        return total

    def estimate(self, messages: list[Message], tools: list[dict[str, Any]] | None = None) -> int:
        return math.ceil(self.raw(messages, tools) * self.factor)

    def calibrate(self, messages: list[Message], actual_prompt_tokens: int, tools: list[dict[str, Any]] | None = None) -> None:
        """Recalibrates the factor on the server measurement.

        Underestimating is risky (context overflow): raise it immediately.
        Overestimating only costs context: lower it gradually.
        Bounded to [1, MAX_FACTOR] so an outlier measurement cannot block the session.
        """
        raw = self.raw(messages, tools)
        if raw <= 0 or actual_prompt_tokens <= 0:
            return
        observed = actual_prompt_tokens / raw
        f = observed if observed > self.factor else 0.7 * self.factor + 0.3 * observed
        self.factor = min(MAX_FACTOR, max(1.0, f))


@dataclass(frozen=True)
class FitResult:
    messages: list[Message]
    dropped: int
    estimated_prompt_tokens: int
    max_tokens: int


def fit_messages(
    messages: list[Message],
    context_length: int,
    max_tokens: int,
    estimator: TokenEstimator,
    safety_margin: float = 0.95,
    min_completion_tokens: int = 64,
    tools: list[dict[str, Any]] | None = None,
) -> FitResult:
    """Truncates the history (oldest first) to fit in the window.

    Always kept: the initial system message and the last message.
    `max_tokens` is reduced if needed, never below `min_completion_tokens`.
    """
    if not messages:
        raise ValueError("no messages")
    budget = int(context_length * safety_margin)
    head = [messages[0]] if messages[0].get("role") == "system" else []
    body = messages[len(head):]
    dropped = 0
    while True:
        candidate = head + body
        est = estimator.estimate(candidate, tools)
        if est + min_completion_tokens <= budget:
            break
        if len(body) <= 1:
            raise ContextOverflowError(
                f"prompt estimated at {est} tokens, usable window {budget} "
                f"(loaded context {context_length}). Shorten the message or increase the context."
            )
        # Remove the oldest exchange; avoid leaving an orphan assistant answer at the top.
        body = body[1:]
        dropped += 1
        while len(body) > 1 and body[0].get("role") in {"assistant", "tool"}:
            body = body[1:]
            dropped += 1
    effective_max = min(max_tokens, budget - est)
    if dropped:
        log.info("context: %d old message(s) removed", dropped)
    if effective_max < max_tokens:
        log.info("context: max_tokens reduced %d -> %d", max_tokens, effective_max)
    return FitResult(candidate, dropped, est, effective_max)
