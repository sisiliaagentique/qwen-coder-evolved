"""Recovery of tool calls that the model wrote as text instead of structured `tool_calls`.

Since LM Studio 0.4.30, tools are rendered with the GGUF's native Hermes template, and the 7B model often
answers `<xml>{"name": …, "arguments": …}</xml>` or a ```json block instead of `<tool_call>…</tool_call>`:
LM Studio then returns no `tool_calls` and nothing is done (observed 2026-12-09, same with 4096 or 8192 context).

Only JSON objects of the exact shape `{"name": <tool exposed to the agent>, "arguments": {…}}` are recovered.
A recovered call goes through EXACTLY the same path as a native one: schema validation, workspace policy,
human approval for writes and commands, audit log. Nothing is executed outside that path.
"""
from __future__ import annotations

import json
import re
from collections.abc import Collection
from typing import Any

MAX_CALLS = 4  # per message, like a reasonable batch of native calls
_DECODER = json.JSONDecoder(strict=False)  # tolerates raw newlines inside strings (frequent in file content)
_WRAPPERS = re.compile(r"```[\w+#-]*\s*\n?|```|</?(?:tool_call|tool_request|xml|tool|function_call|json)>|\[/?TOOL_REQUEST\]",
                       re.IGNORECASE)


def extract_text_tool_calls(content: str, tool_names: Collection[str]) -> tuple[list[dict[str, Any]], str]:
    """Returns (calls in the OpenAI `tool_calls` format, remaining text without the recovered calls)."""
    calls: list[dict[str, Any]] = []
    spans: list[tuple[int, int]] = []
    i = 0
    while len(calls) < MAX_CALLS:
        start = content.find("{", i)
        if start < 0:
            break
        try:
            obj, end = _DECODER.raw_decode(content, start)
        except json.JSONDecodeError:
            i = start + 1
            continue
        i = end
        if not isinstance(obj, dict) or set(obj) - {"name", "arguments", "parameters"}:
            continue
        name = obj.get("name")
        args = obj.get("arguments", obj.get("parameters"))
        if isinstance(args, str):
            try:
                args = _DECODER.decode(args)
            except json.JSONDecodeError:
                continue
        if name not in tool_names or not isinstance(args, dict):
            continue
        calls.append({"type": "function", "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}})
        spans.append((start, end))
    if not calls:
        return [], content
    rest, last = [], 0
    for a, b in spans:
        rest.append(content[last:a])
        last = b
    rest.append(content[last:])
    remaining = _WRAPPERS.sub("", "".join(rest))
    return calls, re.sub(r"\n{3,}", "\n\n", remaining).strip()

